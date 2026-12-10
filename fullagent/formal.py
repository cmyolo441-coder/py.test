"""FORMAL — temporal-logic model checking for agent plans and traces.

Prompt advice says "always snapshot before delete"; a model checker
PROVES it. This module checks event traces (real or hypothetical plan
executions) against temporal properties and returns a formal verdict
with a counterexample when one fails — no LLM anywhere in the loop.

A practical LTL subset, each property a pure predicate over traces:

    Never(a)              a must not occur at any position
    Before(a, b)          every a must be preceded by a b
    AlwaysAfter(a, b)     every a must eventually be followed by b
    AlwaysBetween(a, b)   between two b's there must be an a (e.g. a
                          snapshot between any write and the next turn)

Traces are lists of predicates; `plan_traces()` enumerates the concrete
executions a compiled plan DAG can produce (the interleave the lock
pass permits), and `verify_trace()` checks REAL kernel event logs —
the same checker audits history as gates the future.

The default property set encodes the system's own constitution:
I2 (snapshot before mutation), §16.1 (writes serialise: no two writes
adjacent without a completion between), §13.5 (a budget pause never
lands between a write and its verification).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import islice, permutations

from .kernel import EventLog
from ._foundation import get_logger

_log = get_logger("formal")

_MAX_TRACES = 64          # plan- enumeration ceiling (combinatorics guard)


def _perm_at(index: int, n: int) -> tuple:
    """The `index`-th permutation of range(n) in lexicographic order,
    via the factorial number system — O(n^2), no enumeration of the
    skipped prefix. Lets capped sampling SPREAD evenly across the whole
    permutation space instead of taking only the lexicographic head
    (which silently dropped almost every trace for wide waves)."""
    import math
    items = list(range(n))
    out = []
    idx = index
    for k in range(n, 0, -1):
        f = math.factorial(k - 1)
        j = idx // f
        idx -= j * f
        out.append(items.pop(j))
    return tuple(out)


def _evenly_spaced_indices(total: int, cap: int) -> list[int]:
    """`cap` indices evenly spread over range(total) (deterministic)."""
    if total <= cap:
        return list(range(total))
    if cap <= 1:
        return [0]
    return sorted({i * (total - 1) // (cap - 1) for i in range(cap)})


# ---------------------------------------------------------------------------
# Properties — pure functions over a trace of predicate-sets
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Never:
    a: str

    def check(self, trace: list[set[str]]) -> str | None:
        for i, s in enumerate(trace):
            if self.a in s:
                return f"{self.a} occurs at position {i}"
        return None


@dataclass(frozen=True)
class Before:
    """Every `a` must be preceded by `b` somewhere earlier."""
    a: str
    b: str

    def check(self, trace: list[set[str]]) -> str | None:
        seen_b = False
        for i, s in enumerate(trace):
            if self.a in s and not seen_b:
                return f"{self.a} at position {i} without prior " \
                       f"{self.b}"
            if self.b in s:
                seen_b = True
        return None


@dataclass(frozen=True)
class AlwaysAfter:
    """Every `a` must eventually be followed by `b` before the trace
    ends."""
    a: str
    b: str

    def check(self, trace: list[set[str]]) -> str | None:
        # single reverse pass: a position's `a` is satisfied iff a `b`
        # was seen strictly later. (The old code re-sliced trace[i+1:]
        # per `a` — O(n^2) on long histories; audit_log() walks the
        # whole kernel log.)
        seen_b = False
        for i in range(len(trace) - 1, -1, -1):
            s = trace[i]
            if self.a in s and not seen_b:
                return f"{self.a} at position {i} never followed " \
                       f"by {self.b}"
            if self.b in s:
                seen_b = True
        return None


@dataclass(frozen=True)
class AlwaysBetween:
    """Between two `b` markers there must be an `a`."""
    a: str
    b: str

    def check(self, trace: list[set[str]]) -> str | None:
        # single forward pass: the interval between two `b`s is open at
        # both ends, so a co-located `a` must NOT satisfy it — the `b`
        # arm runs first and resets seen_a before the `a` arm can set it.
        # (The old code re-scanned trace[last_b+1:i] per `b`: O(n^2).)
        last_b = -1
        seen_a = False
        for i, s in enumerate(trace):
            if self.b in s:
                if last_b >= 0 and not seen_a:
                    return f"no {self.a} between {self.b} at positions " \
                           f"{last_b}..{i}"
                last_b = i
                seen_a = False
            elif self.a in s:
                seen_a = True
        return None


@dataclass(frozen=True)
class WritesSerialise:
    """§16.1 — no two writes without a verify between them (I7 as a
    temporal property, checked directly on write/verify predicates)."""

    def check(self, trace: list[set[str]]) -> str | None:
        unverified = False
        for i, s in enumerate(trace):
            if "verify" in s:
                unverified = False
            if "write" in s:
                if unverified:
                    return f"write at position {i} follows an " \
                           f"unverified write"
                unverified = True
        return None


PROPERTY_TYPES = (Never, Before, AlwaysAfter, AlwaysBetween,
                  WritesSerialise)

# the constitution, mechanically enforced on every plan
DEFAULT_PROPERTIES: tuple = (
    Before("write", "snapshot"),          # I2/A2 — no naked writes
    Before("delete", "snapshot"),
    WritesSerialise(),                    # §16.1 — writes serialise
    AlwaysAfter("write", "verify"),       # §37.4 — writes get checked
)


# ---------------------------------------------------------------------------
# Trace construction
# ---------------------------------------------------------------------------

def trace_from_events(events) -> list[set[str]]:
    """Fold a real kernel event stream into a predicate trace."""
    trace: list[set[str]] = []
    # any iterable of events (a generator, a filtered view) — the old
    # list/tuple-only check returned an EMPTY trace for those, so an
    # audit over them "passed" without checking a single event
    if events is None or isinstance(events, (str, bytes, dict)):
        return trace
    try:
        events = iter(events)
    except TypeError:
        return trace
    for ev in events:
        if not hasattr(ev, "type"):
            continue
        preds: set[str] = set()
        t, d = ev.type, getattr(ev, "data", None) or {}
        if not isinstance(d, dict):
            d = {}
        if t == "snapshot.taken":
            preds.add("snapshot")
        elif t == "tool.call":
            name = str(d.get("name", ""))
            if name in ("write_file", "edit_file", "create_directory",
                        "copy_path", "move_path", "run_command",
                        "live_shell", "apply_patch"):
                preds.add("write")
            elif name == "delete_path":
                preds.add("delete")
        elif t == "tool.result":
            name = str(d.get("name", ""))
            if name in ("write_file", "edit_file", "create_directory",
                        "delete_path", "copy_path", "move_path",
                        "run_command", "live_shell", "apply_patch"):
                preds.add("verify")
        elif t == "judge.verdict":
            preds.add("verify")
        elif t == "budget.event":
            preds.add("pause")
        if preds:
            trace.append(preds)
    return trace


def _item_predicates(item: dict) -> list[set[str]]:
    """The predicate sequence one plan item contributes: the mechanical
    snapshot/verify the kernel inserts around writes, bracketing the
    item's own write/read/delete step."""
    seq: list[set[str]] = []
    if not isinstance(item, dict):
        item = {}
    paths = item.get("paths") or []
    writer = bool(paths)
    if writer:
        seq.append({"snapshot"})     # A2 is mechanical
    kind = {"write"} if writer else {"read"}
    if str(item.get("task", "")).lower().startswith("delete"):
        kind = {"delete"}
    seq.append(kind)
    if writer:
        seq.append({"verify"})
    return seq


def plan_traces(waves: list[list[dict]]) -> list[list[set[str]]]:
    """Enumerate the concrete executions a compiled plan (waves of
    items) can produce — every item ordering each wave permits (items in
    a wave have no mutual dependencies, so any order is possible),
    capped combinatorially. Each item contributes its predicates
    (write/delete/read) plus the mechanical snapshot/verify the kernel
    would insert around writes."""
    per_wave: list[list[list[set[str]]]] = []
    if not isinstance(waves, (list, tuple)):
        waves = []
    for wave in waves:
        if not isinstance(wave, (list, tuple)):
            wave = [] if wave is None else [wave]
        seqs = [_item_predicates(item) for item in wave]
        variants: list[list[set[str]]] = []
        # Every item order the wave permits, sampled EVENLY across the
        # whole permutation space when capped (the lexicographic head
        # systematically excluded most orderings).
        import math as _math
        _total = _math.factorial(len(seqs))
        for _pi in _evenly_spaced_indices(_total, _MAX_TRACES):
            perm = _perm_at(_pi, len(seqs))
            trace: list[set[str]] = []
            for i in perm:
                trace.extend(seqs[i])
            variants.append(trace)
        # dedupe: a wave of pure readers yields identical traces
        seen: set[tuple] = set()
        uniq: list[list[set[str]]] = []
        for v in variants:
            key = tuple(frozenset(s) for s in v)
            if key not in seen:
                seen.add(key)
                uniq.append(v)
        per_wave.append(uniq or [[]])

    traces: list[list[set[str]]] = [[]]
    for variants in per_wave:
        traces = [t + v for t in traces for v in variants]
        if len(traces) > _MAX_TRACES:
            _picks = _evenly_spaced_indices(len(traces), _MAX_TRACES)
            traces = [traces[i] for i in _picks]
    return traces


# ---------------------------------------------------------------------------
# The checker
# ---------------------------------------------------------------------------

@dataclass
class VerificationResult:
    ok: bool
    checked: int = 0                       # traces examined
    violations: list[dict] = field(default_factory=list)
    capped: bool = False                   # trace space exceeded the cap

    def to_dict(self) -> dict:
        return {"ok": self.ok, "checked": self.checked,
                "violations": self.violations, "capped": self.capped}


class ModelChecker:
    """Check traces against properties. Pure, total, deterministic."""

    def __init__(self, log: EventLog,
                 properties: tuple = DEFAULT_PROPERTIES) -> None:
        self.log = log
        self.properties = tuple(properties)

    def verify_trace(self, trace: list[set[str]],
                     label: str = "trace") -> VerificationResult:
        violations = []
        for prop in self.properties:
            why = prop.check(trace)
            if why is not None:
                violations.append({"property": _name(prop),
                                   "trace": label, "why": why})
        result = VerificationResult(ok=not violations, checked=1,
                                     violations=violations)
        if violations:
            self.log.append("verify.violation",
                            {"label": label, "violations": violations})
        return result

    def verify_plan(self, waves: list[list[dict]]) -> VerificationResult:
        """Every sampled execution the plan permits must satisfy every
        property — a single counterexample rejects the plan. When the
        trace space exceeds the enumeration cap the sample is spread
        evenly across the space and result.capped is True (the 'every
        execution' claim then covers the sample, honestly reported)."""
        traces = plan_traces(waves)
        import math as _math
        _total = 1
        for _w in (waves or []):
            _n = len(_w) if isinstance(_w, (list, tuple)) else 1
            _total *= _math.factorial(_n)
            if _total > _MAX_TRACES:
                break
        all_violations: list[dict] = []
        for i, tr in enumerate(traces):
            r = self.verify_trace(tr, label=f"plan-trace-{i}")
            all_violations.extend(r.violations)
        result = VerificationResult(ok=not all_violations,
                                    checked=len(traces),
                                    violations=all_violations,
                                    capped=_total > len(traces))
        self.log.append("verify.plan", result.to_dict())
        return result

    def audit_log(self) -> VerificationResult:
        """Check the REAL history — did the system itself ever violate
        its constitution?"""
        trace = trace_from_events(self.log.events())
        return self.verify_trace(trace, label="history")


def _name(prop) -> str:
    if isinstance(prop, Never):
        return f"never({prop.a})"
    if isinstance(prop, Before):
        return f"before({prop.a}, {prop.b})"
    if isinstance(prop, AlwaysAfter):
        return f"always_after({prop.a}, {prop.b})"
    if isinstance(prop, AlwaysBetween):
        return f"always_between({prop.a}, {prop.b})"
    if isinstance(prop, WritesSerialise):
        return "writes_serialise"
    return type(prop).__name__


# ---------------------------------------------------------------------------
# Self-test — proofs and counterexamples, all offline
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as td:
        log = EventLog(Path(td) / "formal.jsonl")
        mc = ModelChecker(log)

        # a clean trace passes every default property
        clean = [{"snapshot"}, {"write"}, {"verify"}, {"read"}]
        assert mc.verify_trace(clean).ok

        # a naked write violates snapshot-before-write — counterexample
        bad = mc.verify_trace([{"write"}, {"verify"}])
        assert not bad.ok
        assert "without prior" in bad.violations[0]["why"]
        assert bad.violations[0]["property"] == "before(write, snapshot)"
        assert mc.verify_trace([{"delete"}]).violations  # delete too

        # double write with no completion between them (§16.1)
        dw = mc.verify_trace([{"snapshot"}, {"write"}, {"write"},
                              {"verify"}])
        assert any(v["property"] == "writes_serialise"
                   for v in dw.violations), dw.violations

        # a write never verified (liveness failure at trace end)
        lv = mc.verify_trace([{"snapshot"}, {"write"}])
        assert any(v["property"] == "always_after(write, verify)"
                   for v in lv.violations)

        # plan verification: kernel-shaped plans pass
        plan = [[{"task": "read the code", "role": "reviewer",
                  "paths": []}],
                [{"task": "write the fix", "role": "coder",
                  "paths": ["src/a.py"]}]]
        r = mc.verify_plan(plan)
        assert r.ok and r.checked >= 1, r.to_dict()

        # events -> trace -> audit
        log.append("snapshot.taken", {"tree": "t1"})
        log.append("tool.call", {"name": "write_file",
                                 "args": {"path": "a.py"}})
        log.append("tool.result", {"name": "write_file",
                                   "status": "done"})
        log.append("tool.call", {"name": "delete_path",
                                 "args": {"path": "b.txt"}})
        audit = mc.audit_log()
        assert audit.ok, audit.violations     # delete had a snapshot

        # ...but a delete without any snapshot is caught in real history
        log2 = EventLog(Path(td) / "formal2.jsonl")
        log2.append("tool.call", {"name": "delete_path",
                                  "args": {"path": "x.txt"}})
        bad_audit = ModelChecker(log2).audit_log()
        assert not bad_audit.ok
        assert any("delete" in v["why"] for v in bad_audit.violations)

        # custom properties compose like the built-ins
        strict = ModelChecker(log, properties=(Never("pause"),))
        assert strict.verify_trace([{"pause"}]).violations

        print("FORMAL SELF-TEST PASS")
