#!/usr/bin/env python3
"""FullAgent Cloud Server.

Run your FullAgent on a VPS; drive it from anywhere (e.g. your phone)
with the tiny `fac` client. ALL compute happens here on the server —
the client only sends your prompt and streams the reply back.

    python3 cloudserve.py [--port 18791] [--host 127.0.0.1]

Endpoints (token auth required on all):
    GET  /health                        -> {"ok": true, ...}
    POST /chat  {"prompt": "..."}       -> text/event-stream (SSE)
        events: token | reasoning | tool | status | done | error

Auth:  Authorization: Bearer <token>
       (or ?token=<token> for convenience)
       The token auto-generates on first run and lives at
       ~/.fullagent-cloud/token (mode 600). Anyone holding the
       server URL + token can run commands as the server user —
       keep both private.

Security model: binds 127.0.0.1 by default; expose it with a tunnel
(cloudflared) or VPN. Tool calls are AUTO-APPROVED — this is your
personal server, not a multi-user service.

Conversation state persists in FullAgent's normal event log, so a
restart keeps your history. One turn runs at a time (a second
concurrent POST gets 429).
"""

from __future__ import annotations

import argparse
import http.server
import ipaddress
import json
import os
import queue
import secrets
import socketserver
import sys
import threading
import time
import urllib.parse

CLOUD_DIR = os.path.expanduser("~/.fullagent-cloud")
TOKEN_FILE = os.path.join(CLOUD_DIR, "token")

_agent = None
_agent_lock = threading.Lock()
_turn_lock = threading.Lock()


_token_cache: "tuple[float, str] | None" = None  # (mtime, token)
_token_lock = threading.Lock()


def _create_token() -> str:
    tok = secrets.token_urlsafe(32)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tok + "\n")
    os.chmod(TOKEN_FILE, 0o600)
    return tok


def get_token(_created: "list | None" = None) -> str:
    """The server's auth token (generated on first run).

    Cached and re-read only when the token file's mtime changes: the old
    version read (and could re-create) the file on EVERY request, from
    every handler thread — two concurrent first requests could each mint
    a different token, and deleting the file at runtime silently rotated
    the token. A token file that disappears while serving keeps the
    cached token. ``_created`` (internal) gets True appended when a new
    token was minted by this call.
    """
    global _token_cache
    with _token_lock:
        try:
            mtime = os.stat(TOKEN_FILE).st_mtime
        except OSError:
            mtime = None
        if _token_cache is not None and (mtime is None
                                         or mtime == _token_cache[0]):
            return _token_cache[1]
        tok = ""
        if mtime is not None:
            try:
                with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                    tok = f.read().strip()
            except (OSError, UnicodeDecodeError):
                tok = ""
        if not tok:
            if _token_cache is not None:
                return _token_cache[1]
            os.makedirs(CLOUD_DIR, mode=0o700, exist_ok=True)
            tok = _create_token()
            if _created is not None:
                _created.append(True)
            try:
                mtime = os.stat(TOKEN_FILE).st_mtime
            except OSError:
                mtime = 0.0
        _token_cache = (mtime if mtime is not None else 0.0, tok)
        return tok


def _is_loopback(host: str) -> bool:
    h = (host or "").strip().strip("[]").lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False  # "127.evil.example" startswith("127.") used to pass


def _ensure_working_model(cfg) -> str:
    """Fresh machines default to stealth/union-alpha (kilo), which has no
    embedded key — every turn would fail with "no API key". Fall back to
    a free model whose key is embedded, so the server works zero-config.
    Override with FULLAGENT_CLOUD_MODEL=<model-id>."""
    from fullagent.config import MODELS, PROVIDERS
    by_id = {m.id: m for m in MODELS}

    def has_key(model_id: str) -> bool:
        m = by_id.get(model_id)
        return bool(m and PROVIDERS.get(m.provider)
                    and PROVIDERS[m.provider].api_key)

    wanted = os.environ.get("FULLAGENT_CLOUD_MODEL", "").strip()
    if wanted and has_key(wanted):
        cfg.model_id = wanted
        return wanted
    current = getattr(cfg, "model_id", "")
    if has_key(current):
        return current
    for mid in ("deepseek-v4.1-flash-1017", "mistral-large-4",
                "ernie-5.5-flash-preview",
                "baidu/ernie-5.5-flash-preview:free"):
        if has_key(mid):
            cfg.model_id = mid
            return mid
    return current  # last resort: leave it, turns will report the key error


def get_agent():
    """Build (once) the shared Agent. Fail fast at startup."""
    global _agent
    with _agent_lock:
        if _agent is None:
            from fullagent import config
            from fullagent.agent import Agent
            from fullagent.config import Config

            config.ensure_dirs()
            cfg = Config.load()
            model = _ensure_working_model(cfg)
            _agent = Agent(cfg)
            print(f"[cloud] model: {model}", flush=True)
        return _agent


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "FullAgentCloud/1.0"
    # Socket timeout for every read/write on the connection. Without it a
    # client that connects and never sends its request line (or stalls
    # mid-body) pinned a handler thread forever — unauthenticated, so
    # anyone who can reach the port could exhaust threads. The SSE
    # stream writes a keepalive every 15s, well inside this.
    timeout = 60

    def log_message(self, fmt, *args):  # quieter logs
        msg = fmt % args
        # redact query-string tokens (e.g. ?token=...) from request logs
        if "token=" in msg:
            import re
            msg = re.sub(r"token=[^ &]+", "token=***", msg)
        sys.stderr.write("[cloud] " + msg + "\n")

    # -- helpers ------------------------------------------------------
    def _send_json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _path(self) -> str:
        return urllib.parse.urlparse(self.path).path

    def _authorized(self) -> bool:
        tok = get_token()
        if not tok:
            return False

        def _eq(candidate: str, expected: str) -> bool:
            try:
                return (len(candidate) == len(expected)
                        and secrets.compare_digest(candidate, expected))
            except TypeError:  # non-ASCII header/query value
                return False

        auth = self.headers.get("Authorization", "")
        if _eq(auth, "Bearer " + tok):
            return True
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        cand = qs.get("token", [""])[0]
        return _eq(cand, tok)

    # -- routes -------------------------------------------------------
    def do_GET(self):
        if self._path() == "/health":
            if not self._authorized():
                return self._send_json(401, {"ok": False, "error": "unauthorized"})
            return self._send_json(200, {"ok": True, "service": "fullagent-cloud"})
        return self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self._path() != "/chat":
            return self._send_json(404, {"ok": False, "error": "not found"})
        if not self._authorized():
            return self._send_json(401, {"ok": False, "error": "unauthorized"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return self._send_json(400, {"ok": False, "error": "invalid Content-Length"})
        if length < 0 or length > 10 * 1024 * 1024:
            return self._send_json(413, {"ok": False, "error": "payload too large or negative length"})
        try:
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw_body or b"{}")
        except Exception:
            return self._send_json(400, {"ok": False, "error": "bad json"})
        if not isinstance(data, dict):
            return self._send_json(400, {"ok": False, "error": "json body must be an object"})
        raw_prompt = data.get("prompt")
        if raw_prompt is not None and not isinstance(raw_prompt, str):
            return self._send_json(400, {"ok": False, "error": "prompt must be a string"})
        prompt = (raw_prompt or "").strip()
        if not prompt:
            return self._send_json(400, {"ok": False, "error": "empty prompt"})
        if not _turn_lock.acquire(blocking=False):
            return self._send_json(
                429, {"ok": False, "error": "another turn is running, try again"})
        worker = None
        try:
            worker = self._stream_chat(prompt)
        finally:
            # The lock must be held until the turn REALLY finishes.
            # _stream_chat only waits up to 5s for the worker after a
            # client disconnect; the old code released the lock here
            # unconditionally, so a second turn could start on the same
            # shared Agent while the first was still mutating it —
            # breaking the documented "one turn at a time" guarantee.
            # If the worker is still alive, a daemon watcher releases
            # the lock when it actually exits; otherwise release now.
            if worker is not None and worker.is_alive():
                def _deferred_release(w=worker):
                    w.join()
                    _turn_lock.release()
                threading.Thread(target=_deferred_release,
                                 daemon=True).start()
            else:
                _turn_lock.release()

    # -- SSE streaming ------------------------------------------------
    # Returns the worker thread, so the caller can tell whether the
    # turn is still running when the stream ends (e.g. the client
    # disconnected mid-turn). On a failure before/during the headers
    # with the worker already started, the worker is still returned
    # (not raised) — the caller must not release the turn lock until
    # that worker actually finishes.
    def _stream_chat(self, prompt: str):
        q: "queue.Queue[tuple]" = queue.Queue()
        DONE = object()
        cancelled = threading.Event()

        def _run():
            try:
                agent = get_agent()

                def _noop(*a, **k):
                    pass

                turn = agent.run_turn(
                    prompt,
                    on_token=lambda t: q.put(("token", t)),
                    on_reasoning=lambda r: q.put(("reasoning", r)),
                    on_tool_call=lambda e: q.put(
                        ("tool", getattr(e, "name", "?"))),
                    on_tool_update=_noop,
                    on_status=lambda s: q.put(("status", s)),
                    approve=lambda tool, args: True,
                    should_cancel=cancelled.is_set,
                )
                q.put(("done", json.dumps({
                    "error": turn.error or "",
                    "model": turn.model_id,
                    "duration": round(turn.duration or 0, 2),
                })))
            except Exception as e:  # noqa: BLE001 — report, don't crash
                q.put(("error", f"{type(e).__name__}: {e}"))
            finally:
                q.put((DONE, ""))

        worker = threading.Thread(target=_run, daemon=True)
        worker.start()

        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            def _write(payload: bytes) -> bool:
                try:
                    self.wfile.write(payload)
                    self.wfile.flush()
                    return True
                except OSError:  # broken pipe, reset, socket timeout
                    return False

            try:
                while True:
                    try:
                        etype, payload = q.get(timeout=15)
                    except queue.Empty:
                        if not _write(b": ping\n\n"):  # keepalive
                            return worker
                        continue
                    if etype is DONE:
                        return worker
                    line = "data: %s\n\n" % json.dumps(
                        {"type": etype, "text": payload}, ensure_ascii=False)
                    if not _write(line.encode("utf-8")):
                        return worker
            finally:
                cancelled.set()
                worker.join(timeout=5.0)
                # SSE has no Content-Length: the client only sees EOF when we
                # close. Without this the connection stays open (keep-alive)
                # and the client hangs after DONE.
                self.close_connection = True
        except Exception:
            # Headers/write failed with the turn already running (client
            # gone before the stream started): return the worker so the
            # caller defers the turn-lock release until it finishes,
            # instead of letting a second turn overlap it.
            cancelled.set()
            return worker
        return worker


class ThreadedServer(socketserver.ThreadingMixIn,
                     http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class ThreadedServer6(ThreadedServer):
    # IPv6 listener (HTTPServer defaults to AF_INET: binding "::1"
    # crashed with gaierror Address family not supported).
    import socket as _socket
    address_family = _socket.AF_INET6


def _port_type(value: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(
            f"port must be an integer, got {value!r}")
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError(
            f"port must be 0-65535, got {port}")
    return port


def main() -> int:
    try:
        default_port = int(os.environ.get("FULLAGENT_CLOUD_PORT", "18791"))
    except (TypeError, ValueError):
        # a typo'd env var must not crash startup (argparse would also
        # raise before --help could even run)
        default_port = 18791
    if not 0 <= default_port <= 65535:
        default_port = 18791
    # an empty $FULLAGENT_CLOUD_HOST made the server bind 0.0.0.0 (all
    # interfaces); empty/malformed means "use the safe loopback default"
    default_host = (
        os.environ.get("FULLAGENT_CLOUD_HOST", "").strip() or "127.0.0.1")
    ap = argparse.ArgumentParser(description="FullAgent Cloud Server")
    ap.add_argument("--port", type=_port_type, default=default_port)
    ap.add_argument("--host", default=default_host)
    args = ap.parse_args()
    # --host "" used to bind 0.0.0.0 (all interfaces) — same protection
    # as the empty-env path: empty means the safe loopback default.
    args.host = (args.host or "").strip() or "127.0.0.1"

    created: list = []
    tok = get_token(created)
    if created:
        # shown once, when it is minted — the file is the source of truth
        print(f"[cloud] new token: {tok}", flush=True)
        print(f"[cloud] (saved to {TOKEN_FILE}, mode 600)", flush=True)
    else:
        # never echo the credential into service logs on every restart
        print(f"[cloud] token: in {TOKEN_FILE}", flush=True)
    if not _is_loopback(args.host):
        print(f"[cloud] WARNING: listening on {args.host} — reachable from "
              "the network; tool calls are auto-approved, so anyone with "
              "the token can run commands as this user", file=sys.stderr,
              flush=True)
    get_agent()  # fail fast if the agent can't initialise
    print(f"[cloud] agent ready; listening on {args.host}:{args.port}",
          flush=True)

    _srv_cls = ThreadedServer6 if ":" in args.host else ThreadedServer
    with _srv_cls((args.host, args.port), Handler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
