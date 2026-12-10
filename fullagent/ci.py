"""CI — the continuous-integration pilot: file-watch autopilot.

A personal CI system living inside the agent:

    watch       a background thread snapshots file hashes (mtimes +
                sizes) and polls; a change is a REAL diff, not a touch
    map         changed files map to their tests three ways: name
                convention (test_x.py <-> x.py), import scan (regex
                over test files), and the file's own directory — the
                dependency map grows from what the project actually
                looks like, not a config file
    run         only the IMPACTED tests run (the command is injectable
                — production shells out; the self-test stubs it), and
                every run lands as a ci.run event with exit status
    streaks     green/red streaks are tracked and sealed; a red streak
                is exactly the signal the healer or the main agent
                should react to

The pilot never edits anything — it watches, maps, runs, reports. What
to DO about a red build is the agent's job (and it gets told).
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .kernel import EventLog
from ._foundation import get_logger

_log = get_logger("ci")

_POLL_SECONDS = 2.0
_TEST_NAME = re.compile(r"^(test_[a-z0-9_]+|[a-z0-9_]+_test)\.py$")
# Directories the watch never descends into. The old scan walked every
# file under .git/, node_modules/, virtualenvs… every 2 s (only filtering
# the results afterwards), and impacted_tests() treated the test_*.py
# files of installed packages inside a venv as project tests.
_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "site-packages", ".eggs"})
# RunRecords kept in memory: the watch runs for the whole session and the
# list used to grow without bound (each record holds up to 400 chars of
# output plus the changed/test lists).
_MAX_RECORDS = 200


@dataclass
class RunRecord:
    changed: list[str]
    tests: list[str]
    passed: bool
    output: str = ""
    ts: float = field(default_factory=time.time)


class CIPilot:
    """Watch → map → run → report. Never mutates the project."""

    def __init__(self, log: EventLog, root: Path,
                 runner=None, poll: float = _POLL_SECONDS) -> None:
        """runner(test_files: list[str]) -> (ok: bool, output: str) —
        production runs pytest via the shell; tests stub it."""
        self.log = log
        self.root = Path(root)
        self.runner = runner
        self.poll = poll
        # None = "never scanned yet". An empty dict is a REAL snapshot
        # (an empty project): the old code used {} as the sentinel, so
        # check_once() treated every scan of an empty tree as "first
        # scan" and never reported files added to an empty project
        # (or re-added after everything was deleted).
        self._snapshot: dict[str, tuple[int, int]] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._check_lock = threading.Lock()
        self._life_lock = threading.Lock()
        self.records: list[RunRecord] = []
        self.streak_green = 0
        self.streak_red = 0
        # test-file text cache: impacted_tests() used to re-read EVERY
        # test file on every change — keyed by (path, mtime, size) so
        # unchanged files are never re-read.
        self._test_text_cache: dict[str, tuple[tuple[int, int], str]] = {}

    # -- the file map -----------------------------------------------------------

    def _walk_files(self, onerror=None):
        """Yield (abs_path, rel_posix) for every regular file under root,
        pruning _SKIP_DIRS before descending (symlinked dirs are not
        followed)."""
        root = str(self.root)
        for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            rel_dir = os.path.relpath(dirpath, root)
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                rel = fn if rel_dir == "." else \
                    os.path.join(rel_dir, fn).replace(os.sep, "/")
                yield full, rel

    def _scan(self) -> dict[str, tuple[int, int]] | None:
        """Snapshot (mtime_ns, size) per file, or None when the walk was
        INCOMPLETE (a directory could not be listed): a partial scan
        treated as truth made unreadable trees look like mass deletions
        and fired spurious runs. Callers must retry, not diff vs. None."""
        out: dict[str, tuple[int, int]] = {}
        walk_errors: list[OSError] = []
        try:
            for full, rel in self._walk_files(
                    onerror=lambda e: walk_errors.append(e)):
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                if not os.path.isfile(full):
                    continue
                out[rel] = (st.st_mtime_ns, st.st_size)
        except OSError:
            return None
        if walk_errors:
            return None
        return out

    def _test_text(self, rel: str) -> str:
        """Test file contents, cached by (mtime, size) — unchanged files
        are never re-read from disk."""
        p = self.root / rel
        try:
            st = p.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return ""
        cached = self._test_text_cache.get(rel)
        if cached is not None and cached[0] == sig:
            return cached[1]
        try:
            text = p.read_text(errors="replace")
        except OSError:
            text = ""
        self._test_text_cache[rel] = (sig, text)
        return text

    def impacted_tests(self, changed: list[str]) -> list[str]:
        """Map changed source files to their test files: name twins
        (test_x.py AND x_test.py), importers of the changed module, and
        same-directory tests. Paths are posix-normalised everywhere
        (Windows-safe)."""
        tests = {rel for _full, rel in self._walk_files()
                 if _TEST_NAME.match(rel.rsplit("/", 1)[-1])}
        # prune the text cache: entries for test files that no longer
        # exist would otherwise pin their contents forever on a
        # long-running watch
        for stale in list(set(self._test_text_cache) - tests):
            del self._test_text_cache[stale]
        if not tests:
            return []
        picked: set[str] = set()
        test_text = {t: self._test_text(t) for t in tests}
        for path in changed:
            path = Path(str(path).replace("\\", "/"))
            mod = path.stem
            for t in tests:
                if t.endswith("/test_" + path.name) or \
                        t == f"test_{mod}.py" or \
                        t.endswith(f"/test_{mod}.py") or \
                        t == f"{mod}_test.py" or \
                        t.endswith(f"/{mod}_test.py"):
                    picked.add(t)
            # import/mention scan: only a changed PYTHON module can be
            # imported, and the stem must match as a whole word — the old
            # bare substring test made "a.py"/"io.py"/"x.py" (or any
            # README/config stem) impact every test that contained those
            # letters anywhere.
            if mod and path.suffix == ".py":
                rx = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(mod)
                                + r"(?![A-Za-z0-9_])")
                for t, text in test_text.items():
                    if rx.search(text):
                        picked.add(t)   # imports/mentions the module
            dirn = path.parent.as_posix()
            for t in tests:
                if str(Path(t).parent).replace("\\", "/") == dirn:
                    picked.add(t)       # same directory
        return sorted(picked)

    # -- one cycle -----------------------------------------------------------------

    def check_once(self) -> RunRecord | None:
        """Diff the tree since the last look; run impacted tests.

        Serialised: the watch thread and a manual call (or a second
        start()) used to race on _snapshot / records / streaks, double-
        running the same change and corrupting the streak counters."""
        with self._check_lock:
            return self._check_once_locked()

    def _check_once_locked(self) -> RunRecord | None:
        current = self._scan()
        if current is None:
            return None  # incomplete walk: snapshot stays, retry next tick
        if self._snapshot is not None:
            changed = sorted(
                p for p, sig in current.items()
                if self._snapshot.get(p) != sig)
            disappeared = [p for p in self._snapshot if p not in current]
            # a deleted source file is still a change: its tests must run
            changed = sorted(set(changed) | set(disappeared))
            if changed:
                tests = self.impacted_tests(changed)
                record = RunRecord(changed=changed[:50], tests=tests[:30],
                                   passed=True)
                ran = False
                if tests and self.runner is not None:
                    ran = True
                    try:
                        ok, output = self.runner(tests[:30])
                    except Exception as e:   # a broken runner reports
                        ok, output = False, f"runner failed: {e}"
                    record.passed = bool(ok)
                    record.output = str(output)[:400]
                elif tests:
                    # Impacted tests exist but nothing ran them: NEVER a
                    # green record/streak (the old default passed=True
                    # claimed a pass for tests that never executed).
                    record.passed = False
                    record.output = ("impacted tests NOT run: "
                                     "no runner configured")
                self.records.append(record)
                if len(self.records) > _MAX_RECORDS:
                    del self.records[:len(self.records) - _MAX_RECORDS]
                if record.passed:
                    self.streak_green += 1
                    self.streak_red = 0
                elif ran:
                    self.streak_red += 1
                    self.streak_green = 0
                # else: not-run record moves neither streak — it proved
                # nothing either way.
                self.log.append("ci.run",
                                {"changed": record.changed[:10],
                                 "tests": record.tests[:10],
                                 "passed": record.passed})
                self.log.append("ci.streak",
                                {"green": self.streak_green,
                                 "red": self.streak_red})
                self._snapshot = current
                return record
        self._snapshot = current
        return None

    # -- lifecycle ---------------------------------------------------------------------

    def start(self) -> None:
        """Begin the watch loop in the background."""
        with self._life_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            # a FRESH stop event per loop: clearing the shared one revived a
            # previous loop thread that stop() gave up joining (runner still
            # busy after the 5 s join), leaving two watch loops running
            self._stop = threading.Event()
            stop = self._stop
            with self._check_lock:
                snap = self._scan()
                tries = 0
                while snap is None and tries < 3:
                    tries += 1
                    snap = self._scan()
                self._snapshot = snap if snap is not None else {}
            self.log.append("ci.watch",
                            {"root": str(self.root),
                             "files": len(self._snapshot)}, actor="human")

            def loop():
                while not stop.is_set():
                    try:
                        self.check_once()
                    except Exception:
                        pass          # the pilot never dies mid-watch
                    stop.wait(self.poll)

            self._thread = threading.Thread(target=loop, name="ci:pilot",
                                            daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._life_lock:
            self._stop.set()
            t = self._thread
            self._thread = None
        if t is not None:
            t.join(timeout=5.0)

    def status(self) -> str:
        with self._check_lock:
            last = self.records[-1] if self.records else None
            green, red, nrec = (self.streak_green, self.streak_red,
                                len(self.records))
            running = self._thread is not None and self._thread.is_alive()
        lines = [f"CI PILOT — watching {self.root} "
                 f"({'running' if running else 'stopped'})",
                 f"  streaks: {green} green · "
                 f"{red} red · {nrec} run(s)"]
        if last:
            mark = "✓ green" if last.passed else "✗ RED"
            lines.append(f"  last: {mark} — changed "
                         + ", ".join(last.changed[:4]))
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Self-test — a real temp project, real file changes, stubbed runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import tempfile
    from pathlib import Path as P

    with tempfile.TemporaryDirectory() as td:
        # the watched project lives in a subdir — the CI log stays
        # OUTSIDE it (a watch loop watching its own log sees every run
        # as a change)
        root = P(td) / "proj"
        (root / "app").mkdir(parents=True)
        (root / "tests").mkdir()
        (root / "app" / "parser.py").write_text("def parse(): pass\n")
        (root / "tests" / "test_parser.py").write_text(
            "from app.parser import parse\n")
        (root / "tests" / "test_billing.py").write_text(
            "from app.billing import charge\n")
        (root / "app" / "billing.py").write_text("def charge(): pass\n")
        (root / "README.md").write_text("project\n")

        runs: list[list[str]] = []
        log = EventLog(P(td) / "ci-log.jsonl")

        def runner(tests: list[str]) -> tuple[bool, str]:
            runs.append(tests)
            ok = not any("billing" in t for t in tests)  # billing is broken
            return ok, "1 passed" if ok else "1 failed"

        ci = CIPilot(log, root, runner=runner)

        # name twins + import scan map parser.py to test_parser.py only
        assert ci.impacted_tests(["app/parser.py"]) == \
            ["tests/test_parser.py"]
        # billing change maps to its twin; README maps to nothing
        assert "tests/test_billing.py" in ci.impacted_tests(
            ["app/billing.py"])
        assert ci.impacted_tests(["README.md"]) == []

        # a change with no tests is noted but never fails the build
        first = None
        ci._snapshot = ci._scan()
        (root / "README.md").write_text("project v2\n")
        first = ci.check_once()
        assert first is not None and first.passed and first.tests == []
        assert ci.streak_green == 1

        # a parser change runs its test: green
        time.sleep(0.02)
        (root / "app" / "parser.py").write_text(
            "def parse(): return 42\n")
        second = ci.check_once()
        assert second is not None and second.tests == \
            ["tests/test_parser.py"]
        assert second.passed and ci.streak_green == 2

        # a billing change fails: red streak, runner output captured
        time.sleep(0.02)
        (root / "app" / "billing.py").write_text(
            "def charge(): raise RuntimeError\n")
        third = ci.check_once()
        assert not third.passed and "failed" in third.output
        assert ci.streak_red == 1 and ci.streak_green == 0

        # no change, no run
        assert ci.check_once() is None

        # background watch loop fires on a real change
        ci.start()
        time.sleep(0.05)
        (root / "app" / "parser.py").write_text("def parse(): return 1\n")
        deadline = time.time() + 8
        while time.time() < deadline and len(ci.records) < 4:
            time.sleep(0.2)
        ci.stop()
        assert len(ci.records) >= 4, len(ci.records)
        assert len(runs) >= 2

        kinds = [e.type for e in log.events()]
        assert {"ci.watch", "ci.run", "ci.streak"} <= set(kinds)
        assert "CI PILOT" in ci.status()

        print("CI SELF-TEST PASS")
