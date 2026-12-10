"""Session persistence helpers: save / list / load / resume chat sessions.

A session is a JSON file in ``~/.fullagent/sessions/`` named
``{session_id}.json`` — the same schema and location as
``Agent.save_session()`` in agent.py, so files written by either side are
interchangeable. Messages are capped at the last 200 to bound file size.

This module never imports ``.agent``: it works on any object with
``session_id``, ``cfg.model_id`` and ``messages`` attributes.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

# Max messages kept in a saved session (messages may be large).
MAX_MESSAGES = 200

_STORE_DIR_OVERRIDE: Optional[Path] = None


def set_store_dir(path: str | Path | None) -> None:
    """Override the session store dir (tests). Pass None to reset."""
    global _STORE_DIR_OVERRIDE
    _STORE_DIR_OVERRIDE = Path(path) if path else None


def store_dir() -> Path:
    if _STORE_DIR_OVERRIDE is not None:
        return _STORE_DIR_OVERRIDE
    from . import config  # local import: config has no heavy deps
    return config.SESSIONS_DIR


def _ensure_dir(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)


def _message_text(msg: Any) -> str:
    """Best-effort plain-text preview of one message dict."""
    if not isinstance(msg, dict):
        return str(msg)[:120]
    content = msg.get("content", "")
    if isinstance(content, str):
        return content.strip()[:120]
    if isinstance(content, list):  # content blocks
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                return str(block.get("text", "")).strip()[:120]
    return ""


def _last_user_preview(messages: list) -> str:
    for msg in reversed(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            return _message_text(msg)
    return _message_text(messages[-1]) if messages else ""


# ---------------------------------------------------------------- save ------

def save(agent: Any, session_id: Optional[str] = None,
         path: Optional[Path] = None) -> Optional[Path]:
    """Persist an agent's conversation to the session store.

    Uses the same schema as ``Agent.save_session()``; keeps the last
    ``MAX_MESSAGES`` messages only. Returns the file path, or None on error.
    """
    try:
        sid = session_id or getattr(agent, "session_id", None) or "session"
        sid = Path(str(sid)).name or "session"
        cfg = getattr(agent, "cfg", None)
        model_id = getattr(cfg, "model_id", "") if cfg is not None else ""
        _all_msgs = list(getattr(agent, "messages", []) or [])
        # Keep the system prompt (index 0) plus the newest tail: a plain
        # last-N slice dropped the system prompt entirely past the cap.
        if len(_all_msgs) > MAX_MESSAGES:
            _first = _all_msgs[0] if isinstance(_all_msgs[0], dict) \
                and _all_msgs[0].get("role") == "system" else None
            if _first is not None and MAX_MESSAGES > 1:
                messages = [_first] + _all_msgs[-(MAX_MESSAGES - 1):]
            else:
                messages = _all_msgs[-MAX_MESSAGES:]
        else:
            messages = _all_msgs
        # One non-serializable message (bytes content etc.) must not void
        # the WHOLE save: verify per-message and replace bad ones with a
        # placeholder (pairing repair on resume handles the rest).
        _safe_msgs: list = []
        for _m in messages:
            try:
                json.dumps(_m)
                _safe_msgs.append(_m)
            except (TypeError, ValueError):
                _ph: dict[str, Any] = {
                    "role": _m.get("role", "user") if isinstance(_m, dict)
                    else "user",
                    "content": "[message omitted: not serializable]",
                }
                if isinstance(_m, dict) and _m.get("tool_call_id"):
                    _ph["tool_call_id"] = _m["tool_call_id"]
                _safe_msgs.append(_ph)
        messages = _safe_msgs
        payload: dict[str, Any] = {
            "session_id": sid,
            "model_id": model_id,
            "saved_at": datetime.now().isoformat(),
            "messages": messages,
        }
        todos = getattr(agent, "todos", None)
        if todos:
            try:
                json.dumps(todos)  # only if serializable
                payload["todos"] = todos
            except (TypeError, ValueError):
                pass

        dest = Path(path) if path else store_dir() / f"{sid}.json"
        _ensure_dir(dest.parent)
        # atomic write: never leave a torn/truncated session file
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", dir=str(dest.parent), suffix=".tmp", delete=False,
                encoding="utf-8",
            ) as fh:
                tmp = fh.name
                json.dump(payload, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, dest)
            tmp = None
        finally:
            if tmp is not None:
                # a non-serializable message used to strand one .tmp file
                # in the session dir per failed save, forever
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return dest
    except (OSError, ValueError, TypeError, RuntimeError):
        return None


# ---------------------------------------------------------------- list ------

def list_sessions(limit: int = 50) -> list[dict[str, Any]]:
    """List saved sessions, newest first.

    Each entry: {id, saved_at, model_id, msg_count, preview}.
    """
    d = store_dir()
    if not d.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for fp in d.glob("*.json"):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            # valid JSON but not a session object ("[]", "42", ...):
            # data.get() below would raise AttributeError and kill the
            # whole listing for one stray file
            continue
        messages = data.get("messages") or []
        if not isinstance(messages, list):
            messages = []  # corrupt/hand-edited file: count 0, no crash
        entries.append({
            "id": data.get("session_id") or fp.stem,
            # Coerce to str: mixed saved_at types (int vs str across
            # files) raised TypeError in sort and killed the listing.
            "saved_at": str(data.get("saved_at") or ""),
            "model_id": data.get("model_id") or "",
            "msg_count": len(messages),
            "preview": _last_user_preview(messages) if messages else "",
        })
    entries.sort(key=lambda e: str(e["saved_at"]), reverse=True)
    return entries[:limit]


def latest_session() -> Optional[dict[str, Any]]:
    """Newest saved session entry, or None."""
    sessions = list_sessions(limit=1)
    return sessions[0] if sessions else None


# ---------------------------------------------------------------- load ------

def load(session_id: str) -> Optional[dict[str, Any]]:
    """Load a saved session dict by id. ``"latest"`` resolves newest first."""
    if session_id == "latest":
        entry = latest_session()
        if entry is None:
            return None
        session_id = entry["id"]
    session_id = Path(str(session_id)).name
    fp = store_dir() / f"{session_id}.json"
    if not fp.is_file():
        return None
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # a valid-JSON non-object file is not a session; callers expect a dict
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------- resume -----

def resume_into(agent: Any, data: dict[str, Any]) -> str:
    """Restore a loaded session dict into an agent.

    Replaces ``agent.messages`` and ``agent.session_id`` (plus ``todos`` when
    present). Returns a one-line human-readable summary.
    """
    _raw_msgs = data.get("messages")
    messages = list(_raw_msgs) if isinstance(_raw_msgs, list) else []
    # Session files saved by older versions carry both "reasoning" and
    # "reasoning_content" on assistant turns; kios rejects that with
    # "duplicate field `reasoning_content`". Clean them on the way in.
    try:
        from .client import dedupe_reasoning_fields
        dedupe_reasoning_fields(messages)
    except Exception:  # noqa: BLE001 — resume must never fail on cleanup
        pass
    sid = str(data.get("session_id") or getattr(agent, "session_id", ""))
    # Pairing repair on the way in: a session saved mid-turn or hand-
    # edited can carry orphan tool responses / unanswered calls — the
    # wire layer heals it per-request, but canonical history stayed
    # corrupt and pruners could crash on it. Drop non-dict entries,
    # then reuse the agent's own repair.
    messages = [m for m in messages if isinstance(m, dict)]
    agent.messages = messages
    try:
        repair = getattr(agent, "_repair_message_pairing", None)
        if callable(repair):
            repair("sealed — session resume pairing repair")
        else:
            from .client import (_repair_role_sequence,
                                 _sanitize_messages)
            _repair_role_sequence(messages)
            _sanitize_messages(messages)
    except Exception:
        pass
    if sid:
        agent.session_id = sid
        log = getattr(agent, "log", None)
        if log is not None:
            try:
                log.session = sid
            except AttributeError:
                pass
        # Reseat session-scoped trackers (cost/checkpoints were bound to
        # the startup session and would keep writing into its files).
        try:
            from . import costtrack as _costtrack
            _costtrack.reseat_for_session(agent, sid)
        except Exception:
            pass
        try:
            from . import checkpoints as _checkpoints
            _checkpoints.reseat_for_session(agent, sid)
        except Exception:
            pass
    todos = data.get("todos")
    if todos is not None:
        try:
            agent.todos = todos
        except AttributeError:
            pass

    n_user = sum(1 for m in messages
                 if isinstance(m, dict) and m.get("role") == "user")
    n_asst = sum(1 for m in messages
                 if isinstance(m, dict) and m.get("role") == "assistant")
    preview = _last_user_preview(messages)
    summary = (f"resumed session {sid} — {len(messages)} messages "
               f"({n_user} user / {n_asst} assistant)")
    if preview:
        summary += f"\n  last prompt: {preview[:100]}"
    return summary


# --------------------------------------------------------------- self-test --

def _selftest() -> int:
    """tmp store dir: save fake agent → list → load → resume_into asserts."""
    import tempfile
    from types import SimpleNamespace

    tmp = Path(tempfile.mkdtemp(prefix="fullagent-sessions-test-"))
    set_store_dir(tmp)
    try:
        agent = SimpleNamespace(
            session_id="abc12345",
            cfg=SimpleNamespace(model_id="test-model"),
            messages=[
                {"role": "user", "content": "hello world"},
                {"role": "assistant", "content": "hi there"},
                {"role": "user", "content": "second question"},
            ],
        )

        p = save(agent)
        assert p is not None and p.is_file(), "save failed"
        assert p.name == "abc12345.json", f"unexpected name {p.name}"

        listed = list_sessions()
        assert len(listed) == 1, f"expected 1 session, got {len(listed)}"
        e = listed[0]
        assert e["id"] == "abc12345", e
        assert e["msg_count"] == 3, e
        assert e["model_id"] == "test-model", e
        assert "second question" in e["preview"], e

        data = load("abc12345")
        assert data is not None, "load failed"
        assert data["messages"][0]["content"] == "hello world", data
        assert load("nonexistent") is None, "load should return None"

        # "latest" alias
        data2 = load("latest")
        assert data2 is not None and data2["session_id"] == "abc12345"

        # resume into a fresh agent
        fresh = SimpleNamespace(
            session_id="fresh000",
            cfg=SimpleNamespace(model_id="test-model"),
            messages=[],
        )
        summary = resume_into(fresh, data)
        assert fresh.messages == agent.messages, "messages not restored"
        assert fresh.session_id == "abc12345", "session_id not restored"
        assert "3 messages" in summary and "abc12345" in summary, summary

        # message cap: 250 messages → saved file keeps last 200
        big = SimpleNamespace(
            session_id="big999",
            cfg=SimpleNamespace(model_id="m"),
            messages=[{"role": "user", "content": f"m{i}"} for i in range(250)],
        )
        save(big)
        assert len(load("big999")["messages"]) == 200, "cap not applied"
        listed = list_sessions()
        assert listed[0]["id"] == "big999", "newest-first ordering broken"

        print("PASS: sessions save/list/load/resume_into all OK")
        return 0
    except AssertionError as exc:
        print(f"FAIL: {exc}")
        return 1
    finally:
        set_store_dir(None)


if __name__ == "__main__":
    raise SystemExit(_selftest())
