"""Hippocampus — episodic memory + dead-end ledger.

Closed task nodes are compressed into STRUCTURED episode records (never
prose) and appended to the event log as `memory.episode` events. Approaches
known not to work are appended as `deadend.recorded` events. This module
keeps no state of its own: every query is a pure fold over the log, so
memory survives rewind, replay, and resume for free.

Design (pure Python, stdlib only):
  * Records are plain JSON-serializable dicts — they live in the JSONL log.
  * Dead-end checks are deterministic Python lookups over the fold. No LLM.
  * context_block() renders a compact, prompt-injectable summary.
"""

from __future__ import annotations

from .kernel import EventLog, State, fold
from ._foundation import get_logger

_log = get_logger("memory")

# Rough cap for one field rendered into context_block (~400 tokens total).
_FIELD_CHARS = 120


def _clip(text: str, limit: int = _FIELD_CHARS) -> str:
    """Clip a string for prompt injection without breaking the line format."""
    text = str(text).replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _safe_int(v: object, default: int = 0) -> int:
    """Coerce a log value to int; corrupt log data must not crash rendering."""
    try:
        return int(v)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_float(v: object, default: float = 0.0) -> float:
    """Coerce a log value to float; corrupt log data must not crash rendering."""
    try:
        return float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


class Hippocampus:
    """Episodic memory projected from `memory.episode` / `deadend.recorded`
    events in the log. All reads fold the log; writes append to it."""

    def __init__(self, log: EventLog) -> None:
        self.log = log
        # rendered context_block cache: (branch, head seq, max_episodes)
        # -> text. context_block() runs every turn for prompt injection;
        # rebuilding the strings from the fold each time is pure waste
        # when the log has not advanced.
        self._ctx_cache: tuple | None = None
        # Archive dead-end cache: ((path, mtime_ns, size), {signatures}).
        # The fold only sees the RAM window; dead-ends older than it were
        # forgotten (and retried). Stat-keyed so the archive is rescanned
        # only when it actually grows.
        self._archive_sigs_cache: tuple | None = None

    # -- writes ------------------------------------------------------------

    def _validate_dead_ends(self, dead_ends: list) -> list[dict]:
        """Normalize dead-end entries to record dicts, raising BEFORE any
        event is appended so a bad entry cannot leave a half-sealed write
        (episode sealed, dead-ends missing)."""
        out: list[dict] = []
        for entry in dead_ends:
            if isinstance(entry, dict):
                signature = str(entry.get("signature", "")).strip()
                reason = str(entry.get("reason", "")).strip()
                scope = str(entry.get("scope", "session"))
                confidence = str(entry.get("confidence", "definitive"))
            else:
                signature = str(entry).strip()
                reason = ""
                scope = "session"
                confidence = "definitive"
            if not signature:
                raise ValueError(
                    "record_dead_end requires a non-empty signature")
            out.append({"signature": signature, "reason": reason,
                        "scope": scope, "confidence": confidence})
        return out

    def record_episode(self, *, goal: str, approach: str,
                       actions: list[str], outcome: str,
                       artifacts: list[str] | None = None,
                       facts: list[str] | None = None,
                       lesson: str | None = None,
                       dead_ends: list | None = None,
                       cost_usd: float = 0.0, steps: int = 0) -> dict:
        """Compress a closed task node into a STRUCTURED record (never prose)
        and emit a 'memory.episode' event. Returns the record dict.
        If dead_ends is given, also call record_dead_end for each entry
        (a signature string, or a dict with signature/reason/scope/confidence)."""
        # validate first: no partial writes
        validated_dead_ends = self._validate_dead_ends(list(dead_ends or []))
        for de in validated_dead_ends:
            if not de["reason"]:
                de["reason"] = f"failed while pursuing: {goal}"
        record = {
            "goal": goal,
            "approach": approach,
            "actions": list(actions),
            "outcome": outcome,
            "artifacts": list(artifacts or []),
            "facts": [str(f) for f in (facts or [])],
            "lesson": lesson,
            # the NORMALIZED entries — not the caller's raw input, so the
            # record always holds dicts (never bare signature strings)
            # and always agrees with the sealed deadend.recorded events.
            # Reasons are filled BEFORE the episode is appended so the
            # in-memory event and the bytes on disk never diverge.
            "dead_ends": validated_dead_ends,
            "cost_usd": float(cost_usd),
            "steps": int(steps),
        }
        # Dead-ends FIRST: a crash between the two appends used to leave
        # an episode whose nested dead-ends were invisible to every read
        # (reads scan only deadend.recorded folds) — the exact failures
        # the episode was meant to teach were silently forgotten.
        for de in validated_dead_ends:
            self.log.append("deadend.recorded", de)
        self.log.append("memory.episode", record)
        return record

    def record_dead_end(self, *, signature: str, reason: str,
                        scope: str = "session",
                        confidence: str = "definitive") -> dict:
        """Record an approach known NOT to work. Emit 'deadend.recorded'.
        signature = canonical hash/id of the approach. Returns the dict."""
        signature = (signature or "").strip()
        # an empty signature would make is_dead_end("") match every
        # caller's query, freezing the agent into thinking "everything has
        # failed". Refuse to seal such a record so the bug is loud, not
        # silent.
        if not signature:
            raise ValueError("record_dead_end requires a non-empty signature")
        if not (reason or "").strip():
            # same reasoning — a dead-end without a reason is an audit hole
            raise ValueError("record_dead_end requires a non-empty reason")
        record = {
            "signature": signature,
            "reason": reason,
            "scope": scope,
            "confidence": confidence,
        }
        self.log.append("deadend.recorded", record)
        return record

    # -- reads (pure folds, no LLM) -----------------------------------------

    @staticmethod
    def _is_blocking_dead_end(d) -> bool:
        """Tentative/low-confidence dead-ends do not BLOCK; everything
        else does. (The agent's own auto-recorder seals failures with
        confidence="contextual" + scope="session" for an EXACT approach
        signature — that must keep blocking identical retries, which is
        the ledger's §14.3 purpose. Only explicitly tentative entries are
        context-only. Legacy entries without confidence count as
        blocking, matching the record-time default.)"""
        if not isinstance(d, dict):
            return False
        conf = d.get("confidence")
        if conf is None:
            return True
        return str(conf).strip().lower() not in (
            "tentative", "low", "uncertain", "weak")

    def _archive_dead_end_sigs(self) -> set[str]:
        """Signatures of definitive dead-ends in the FULL archive —
        the fold's RAM window forgets older ones. Stat-keyed cache:
        rescanned only when the archive file actually changes."""
        try:
            path = self.log.archive_path
            st = path.stat()
            key = (str(path), st.st_mtime_ns, st.st_size)
        except Exception:
            return set()
        cached = self._archive_sigs_cache
        if cached is not None and cached[0] == key:
            return cached[1]
        sigs: set[str] = set()
        try:
            import json as _json
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if "deadend.recorded" not in line:
                        continue
                    try:
                        d = _json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(d, dict) \
                            or d.get("type") != "deadend.recorded":
                        continue
                    data = d.get("data") or {}
                    if isinstance(data, dict) and self._is_blocking_dead_end(data):
                        sig = str(data.get("signature", "")).strip()
                        if sig:
                            sigs.add(sig)
        except OSError:
            return set()
        self._archive_sigs_cache = (key, sigs)
        return sigs

    def is_dead_end(self, signature: str) -> bool:
        """Deterministic check (no LLM): is this signature in the ledger?
        Fold the log and scan State.dead_ends."""
        signature = (signature or "").strip()
        if not signature:
            # an empty query must never match: a hand-edited or older log
            # could carry an empty-signature entry, and matching it would
            # freeze the agent into thinking "everything has failed" —
            # the same reason record_dead_end refuses to seal one.
            # (Stored signatures are stripped at write time, so the
            # stripped query is the faithful comparison.)
            return False
        st = fold(self.log)
        if any(isinstance(d, dict) and d.get("signature") == signature
               and self._is_blocking_dead_end(d) for d in st.dead_ends):
            return True
        # Legacy episodes sealed before the dead-end-first ordering may
        # carry dead-ends ONLY nested inside the episode record.
        for ep in st.episodes:
            if not isinstance(ep, dict):
                continue
            for de in ep.get("dead_ends") or []:
                if isinstance(de, dict) \
                        and str(de.get("signature", "")).strip() == signature \
                        and self._is_blocking_dead_end(de):
                    return True
        # Older than the RAM window: consult the archive signature set.
        return signature in self._archive_dead_end_sigs()

    def recent_episodes(self, n: int = 5) -> list[dict]:
        """Return the last n episode records from the fold, newest first."""
        if n <= 0:
            return []
        st = fold(self.log)
        return list(reversed(st.episodes[-n:]))

    def _all_facts(self, st: State) -> list[str]:
        """Deduplicated, order-preserving facts from episodes + top-level."""
        seen: set[str] = set()
        out: list[str] = []
        for ep in st.episodes:
            for fact in ep.get("facts") or []:
                fact = str(fact)
                if fact not in seen:
                    seen.add(fact)
                    out.append(fact)
        # top-level learned facts (goal proofs, team worker results)
        for f in st.facts:
            fact = str(f.get("fact", ""))
            if fact and fact not in seen:
                seen.add(fact)
                out.append(fact)
        return out

    def facts(self) -> list[str]:
        """Aggregate all 'facts' across episodes, deduplicated, order-preserving."""
        return self._all_facts(fold(self.log))

    def context_block(self, max_episodes: int = 3) -> str:
        """Render a compact, prompt-injectable text block summarizing recent
        episodes, learned facts, and active dead-ends. Kept <= ~400 tokens
        by clipping each rendered field.

        The rendering is cached per (branch, log head): the block is
        rebuilt only when the log actually advanced.
        """
        # PERF: keyed on the memory CONTENT, not the log head. The head
        # moves on every event (tool results, dispatches, cost records),
        # so the old head key re-rendered — re-walking every episode,
        # fact and dead end — on every model call. The block only depends
        # on the fold's episode/fact/dead-end lists, which grow at the end
        # of one cached State object; identity of the State plus each
        # list's length and newest record pins the content exactly.
        st = fold(self.log)
        lists = (st.episodes, st.facts, st.dead_ends)
        key = (self.log.branch, max_episodes,
               tuple(len(lst) for lst in lists))
        # the newest records themselves are held (compared by identity),
        # so a recycled id() can never fake a cache hit
        tails = tuple(lst[-1] if lst else None for lst in lists)
        cached = self._ctx_cache
        if cached is not None and cached[0] == key and cached[1] is st \
                and all(a is b for a, b in zip(cached[2], tails)):
            return cached[3]
        text = self._render_context_block(max_episodes, st)
        self._ctx_cache = (key, st, tails, text)
        return text

    # newest unique dead ends rendered into the prompt block
    _MAX_DEAD_ENDS = 12

    def _render_context_block(self, max_episodes: int = 3,
                              st: State | None = None) -> str:
        if st is None:
            st = fold(self.log)
        lines: list[str] = ["MEMORY"]

        episodes = st.episodes[-max_episodes:] if max_episodes > 0 else []
        if episodes:
            lines.append("RECENT EPISODES (newest first):")
            for ep in reversed(episodes):
                lines.append(
                    f"- [{_clip(ep.get('outcome', '?'), 20)}] "
                    f"goal: {_clip(ep.get('goal', ''))} | "
                    f"approach: {_clip(ep.get('approach', ''))} | "
                    f"steps: {_safe_int(ep.get('steps', 0))} | "
                    f"cost: ${_safe_float(ep.get('cost_usd', 0.0)):.4f}"
                )
                if ep.get("lesson"):
                    lines.append(f"  lesson: {_clip(ep['lesson'])}")

        facts = self._all_facts(st)
        if facts:
            lines.append("FACTS:")
            lines.extend(f"- {_clip(f)}" for f in facts[-12:])

        if st.dead_ends:
            lines.append("DEAD ENDS (do not retry):")
            seen_sigs: set[str] = set()
            for d in reversed(st.dead_ends):
                if not isinstance(d, dict):
                    continue
                if not self._is_blocking_dead_end(d):
                    continue  # tentative entries don't block (see above)
                # Clip the SIGNATURE too: it was inserted raw, so a
                # signature containing a newline + fake instruction broke
                # the line format (prompt injection via a recorded
                # signature — reason/confidence were already clipped).
                sig = _clip(str(d.get("signature", "")))
                if sig in seen_sigs:
                    continue
                if len(seen_sigs) >= self._MAX_DEAD_ENDS:
                    # PROMPT GROWTH FIX: every distinct failure became a
                    # permanent line of the system prompt, so the prompt
                    # (and every request) grew for the whole session.
                    # Only the newest unique dead ends are injected;
                    # is_dead_end() still checks the full ledger.
                    break
                seen_sigs.add(sig)
                lines.append(
                    f"- {sig} — {_clip(d.get('reason', ''))} "
                    f"({_clip(d.get('confidence', 'definitive'), 20)})"
                )
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import json
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as td:
        log = EventLog(Path(td) / "memory-test.jsonl")
        hip = Hippocampus(log)

        rec = hip.record_episode(
            goal="fix the parser",
            approach="rewrite tokenizer",
            actions=["read parser.py", "edit tokenizer", "run tests"],
            outcome="success",
            artifacts=["parser.py"],
            facts=["tokenizer is line-based", "tests live in tests/",
                   "tokenizer is line-based"],
            lesson="run the test suite after every edit",
            dead_ends=[{"signature": "sha256:abc123",
                        "reason": "regex approach hit catastrophic backtracking"}],
            cost_usd=0.0123,
            steps=4,
        )
        assert rec["goal"] == "fix the parser"
        assert rec["steps"] == 4
        assert rec["dead_ends"][0]["signature"] == "sha256:abc123"
        json.dumps(rec)  # record must be JSON-serializable

        hip.record_dead_end(signature="sha256:def456",
                            reason="API requires a token we do not have")

        assert hip.is_dead_end("sha256:abc123")      # via episode dead_ends
        assert hip.is_dead_end("sha256:def456")      # recorded directly
        assert not hip.is_dead_end("sha256:unknown")

        recent = hip.recent_episodes(5)
        assert len(recent) == 1 and recent[0]["goal"] == "fix the parser"

        assert hip.facts() == ["tokenizer is line-based",
                               "tests live in tests/"]  # deduped, ordered

        block = hip.context_block()
        assert "MEMORY" in block
        assert "fix the parser" in block
        assert "sha256:def456" in block
        assert len(block) < 1600  # ~400-token budget

        print("MEMORY SELF-TEST PASS")
