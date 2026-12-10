"""OpenCode CLI backend: drive `opencode run --standalone` as a model.

Why this exists: OpenCode's free Zen models work through the official
OpenCode client (its requests carry the official harness prompt and are
allowanced by the gateway), while direct API-key calls to the same free
models with the same key hit `FreeUsageLimitError`. So instead of
replicating the official client's request shape, this backend runs the
official binary itself — the same way `devincli` wraps the Devin CLI:

  * history is flattened with devincli.build_prompt (which instructs the
    model to emit tool calls as <tool_call> JSON markup, never to act),
  * the built-in `plan` agent is used: it keeps the official prompt (so
    free allowance applies) and is read-only by construction, and it
    runs in an empty temp cwd so even its own reads are harmless,
  * `--format json` events are parsed: text parts become the reply,
    <tool_call> markup becomes OpenAI-shaped tool_calls (devincli's
    parser), and the FullAgent loop executes them itself.

No OpenCode prompt text is copied into this repo; the binary supplies
its own. Auth is whatever `opencode auth` stored (the user's logged-in
OpenCode account / API key in the OpenCode credential store).
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import config
from . import devincli
from .cancelguard import TurnCancelled, cancel_requested, kill_process_group
from .client import APIError, StreamResult

_OPENCODE_BIN_ENV = "FULLAGENT_OPENCODE_BIN"


def _binary() -> str:
    override = os.environ.get(_OPENCODE_BIN_ENV)
    if override:
        return override
    found = shutil.which("opencode")
    if found:
        return found
    cand = Path.home() / ".opencode" / "bin" / "opencode"
    return str(cand) if cand.is_file() else "opencode"


def is_opencode_cli(provider) -> bool:
    return getattr(provider, "key", "") == "opencode-cli"


def _safe_callback(fn, *args) -> None:
    if fn is None:
        return
    try:
        fn(*args)
    except Exception:
        pass


def _run(provider, model: config.Model, effort: config.Effort,
         messages: list[dict], tools: list[dict] | None, timeout: float,
         on_token, on_reasoning, on_tool_start, on_tool_args,
         should_cancel, on_status) -> StreamResult:
    if cancel_requested(should_cancel):
        raise TurnCancelled("opencode cli call cancelled by user")
    # Firm preamble: the plan agent otherwise answers file tasks with its
    # OWN read tools (in the empty temp cwd) instead of emitting the
    # <tool_call> markup the FullAgent loop needs to execute itself.
    prompt = (
        "IMPORTANT: You are the model backend for another agent program. "
        "NEVER use your built-in tools (read, glob, grep, edit, shell, "
        "web) — not even to peek at files. Your working directory is an "
        "empty sandbox, not the user's project. To act on the user's "
        "project, emit <tool_call>{\"name\": \"tool_name\", \"arguments\": "
        "{...}}</tool_call> blocks exactly as the Tools section below "
        "specifies and let the caller execute them. If no tool is "
        "needed, answer in plain text. Never claim you performed an "
        "action you only described.\n\n"
        + devincli.build_prompt(model.id, messages, tools))
    _safe_callback(on_status, "opencode cli: running plan agent (free)…")

    workdir = tempfile.mkdtemp(prefix="fullagent-oc-")
    argv = [_binary(), "run", "--standalone", "--format", "json",
            "--agent", "plan", "-m", f"opencode/{model.id}", prompt]
    try:
        proc = subprocess.Popen(
            argv, cwd=workdir, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            **({"start_new_session": True} if os.name == "posix" else {}))
    except OSError as e:
        shutil.rmtree(workdir, ignore_errors=True)
        raise APIError(
            f"opencode CLI could not be started ({e}). Install OpenCode "
            "or set FULLAGENT_OPENCODE_BIN to the binary path.",
            status=0) from e

    lines_q: queue.Queue = queue.Queue()
    stderr_tail: list[str] = []

    def _pump_stdout() -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                lines_q.put(line)
        except Exception:
            pass
        lines_q.put(None)

    def _pump_stderr() -> None:
        try:
            for line in proc.stderr:  # type: ignore[union-attr]
                stderr_tail.append(line.rstrip())
                del stderr_tail[:-50]
        except Exception:
            pass

    threading.Thread(target=_pump_stdout, daemon=True,
                     name="opencodecli-out").start()
    threading.Thread(target=_pump_stderr, daemon=True,
                     name="opencodecli-err").start()

    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    usage = None
    deadline = time.monotonic() + max(1.0, float(timeout or 300))
    try:
        while True:
            if cancel_requested(should_cancel):
                kill_process_group(proc, wait=2.0)
                raise TurnCancelled("opencode cli call cancelled by user")
            if time.monotonic() > deadline:
                kill_process_group(proc, wait=2.0)
                raise APIError(
                    f"opencode cli timed out during run "
                    f"(>{timeout:g}s)", status=0)
            try:
                line = lines_q.get(timeout=0.25)
            except queue.Empty:
                continue
            if line is None:
                break
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue  # banner/plain lines on stdout: not events
            if not isinstance(ev, dict):
                continue
            etype = ev.get("type")
            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
            if etype == "text":
                txt = part.get("text") or ""
                if txt:
                    text_parts.append(txt)
                    _safe_callback(on_token, txt)
            elif etype == "reasoning":
                txt = part.get("text") or ""
                if txt:
                    reasoning_parts.append(txt)
                    _safe_callback(on_reasoning, txt)
            elif etype == "error":
                err = ev.get("error")
                detail = (err.get("message") if isinstance(err, dict)
                          else str(err or "unknown error"))
                kill_process_group(proc, wait=2.0)
                raise APIError(f"opencode cli: {detail}"[:300], status=0)
            elif etype == "step_finish":
                toks = part.get("tokens") or {}
                if isinstance(toks, dict) and toks:
                    try:
                        usage = {
                            "prompt_tokens": int(toks.get("input") or 0),
                            "completion_tokens": int(
                                toks.get("output") or 0),
                        }
                    except (TypeError, ValueError, OverflowError):
                        usage = None
        try:
            rc = proc.wait(timeout=5)
        except Exception:
            kill_process_group(proc, wait=2.0)
            rc = proc.poll()
    finally:
        if proc.poll() is None:
            kill_process_group(proc, wait=2.0)
        shutil.rmtree(workdir, ignore_errors=True)

    if cancel_requested(should_cancel):
        raise TurnCancelled("opencode cli call cancelled by user")

    raw = devincli._strip_summary("".join(text_parts))
    if not raw.strip():
        tail = " ".join(stderr_tail[-3:])[:300]
        raise APIError(
            f"opencode cli produced no output (exit {rc})"
            + (f": {tail}" if tail else ""), status=0)
    schemas = devincli._tool_schemas(tools)
    content, calls = devincli._parse_tool_calls(raw, schemas)
    content, inline = devincli._extract_inline_calls(content, schemas)
    calls.extend(inline)
    for i, tc in enumerate(calls, 1):
        tc["id"] = f"call_{i}"
        _safe_callback(on_tool_start, tc["function"]["name"])
        _safe_callback(on_tool_args, tc["function"]["name"],
                       tc["function"]["arguments"])
    finish = "tool_calls" if calls else "stop"
    return StreamResult(content=content,
                        reasoning="".join(reasoning_parts),
                        tool_calls=calls, finish_reason=finish,
                        usage=usage, model=model.id)


def chat_stream(provider, model: config.Model, effort: config.Effort,
                messages: list[dict], tools: list[dict] | None,
                on_token=None, on_reasoning=None, on_tool_start=None,
                on_tool_args=None, should_cancel=None,
                timeout: float = config.DEFAULT_TIMEOUT,
                on_status=None, **_ignored) -> StreamResult:
    """Drop-in for client.chat_stream when provider.key == 'opencode-cli'."""
    return _run(provider, model, effort, messages, tools, timeout,
                on_token, on_reasoning, on_tool_start, on_tool_args,
                should_cancel, on_status)


def chat_blocking(provider, model: config.Model, effort: config.Effort,
                  messages: list[dict], tools: list[dict] | None,
                  timeout: float = config.DEFAULT_TIMEOUT,
                  should_cancel=None, **_ignored) -> StreamResult:
    """Drop-in for client.chat_blocking (non-streaming callers)."""
    return _run(provider, model, effort, messages, tools, timeout,
                None, None, None, None, should_cancel, None)


# ---------------------------------------------------------------------------
# Self-test: fake `opencode` binary emitting --format json events.
# ---------------------------------------------------------------------------

def _self_test() -> None:
    import stat
    tmp = Path(tempfile.mkdtemp(prefix="occli-selftest-"))
    fake = tmp / "fake-opencode"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json,sys\n"
        "print(json.dumps({'type':'text','part':{'type':'text','text':"
        "'hi <tool_call>{\"name\": \"read_file\", \"arguments\": "
        "{\"path\": \"a.txt\"}}</tool_call>'}}))\n"
        "print(json.dumps({'type':'step_finish','part':{'tokens':"
        "{'input': 10, 'output': 5}}}))\n",
        encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    class _P:
        key = "opencode-cli"

    class _M:
        id = "muse-ember-1.1-free"

    class _E:
        key = "low"

    tools = [{"type": "function", "function": {
        "name": "read_file", "description": "read",
        "parameters": {"type": "object",
                       "properties": {"path": {"type": "string"}}}}}]
    _prev = os.environ.get(_OPENCODE_BIN_ENV)
    os.environ[_OPENCODE_BIN_ENV] = str(fake)
    try:
        res = chat_blocking(
            _P(), _M(), _E(),  # type: ignore[arg-type]
            [{"role": "user", "content": "read a.txt"}],
            tools, timeout=30)
    finally:
        if _prev is None:
            os.environ.pop(_OPENCODE_BIN_ENV, None)
        else:
            os.environ[_OPENCODE_BIN_ENV] = _prev
        shutil.rmtree(tmp, ignore_errors=True)
    assert res.content.startswith("hi"), res
    assert len(res.tool_calls) == 1, res.tool_calls
    assert res.tool_calls[0]["function"]["name"] == "read_file"
    assert res.finish_reason == "tool_calls"
    assert is_opencode_cli(_P())
    print("opencodecli ok")


if __name__ == "__main__":
    _self_test()
