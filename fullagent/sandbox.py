"""Sandboxed command execution with a graceful degradation chain.

Real isolation, picked from what the machine actually provides:

  1. ``bwrap`` (bubblewrap) — full container-style sandbox: read-only host
     binds (``--ro-bind /usr /usr``), private ``--tmpfs /tmp``,
     ``--unshare-net`` for network isolation.
  2. ``unshare`` — ``unshare -n`` gives a private network namespace
     (no external connectivity) while the command still runs normally.
  3. ``rlimit`` — plain subprocess, but with real kernel resource limits
     applied in the child via ``preexec_fn``: ``RLIMIT_CPU`` (CPU time),
     ``RLIMIT_AS`` (address space), ``RLIMIT_FSIZE`` (max file size).

Backends are *functionally* probed, not just ``which``-ed: a backend only
counts as available if we can actually spawn a trivial command through it.
The tool result always names the backend that was really used — the
isolation level is never faked.

Engine::

    info = sandbox_info()        # {'bwrap': False, 'unshare': True, ...}
    res  = run_sandboxed("echo hello")
    # {'sandbox': 'unshare', 'returncode': 0, 'stdout': 'hello\n', ...}

LLM tools (see :func:`register`)::

    SandboxedRun — run a shell command under the best available sandbox
    SandboxInfo  — report which sandbox backends this machine has

Only stdlib + ``.tools`` are imported (``Tool`` for the registry).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from typing import Any

from .tools import RISK_CONFIRM, RISK_SAFE, Tool

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BACKEND_BWRAP = "bwrap"
BACKEND_UNSHARE = "unshare"
BACKEND_RLIMIT = "rlimit"

DEFAULT_TIMEOUT = 60.0    # sane default for sandboxed one-shots
MAX_TIMEOUT = 3600.0      # hard cap: 1 hour
MIN_TIMEOUT = 1.0

# Default resource ceilings for the weakest (rlimit) backend — and also
# applied as a safety floor under the other backends.
DEFAULT_CPU_LIMIT = 120          # seconds of CPU time
DEFAULT_MEM_LIMIT_MB = 1024      # address space, MiB
DEFAULT_FSIZE_LIMIT_MB = 100     # single file size, MiB

# ---------------------------------------------------------------------------
# Backend detection (functional probes, cached)
# ---------------------------------------------------------------------------

_detection_cache: dict[str, bool] | None = None


def _probe(argv: list[str]) -> bool:
    """Return True only if `argv` actually executes with rc 0."""
    try:
        r = subprocess.run(argv, capture_output=True, timeout=15)
        return r.returncode == 0
    except Exception:
        return False


def _bwrap_usable() -> bool:
    if shutil.which("bwrap") is None:
        return False
    # Probe with the REAL command builder, not a minimal hand-rolled argv:
    # the minimal probe bound only /usr (no /lib64 etc. and no PATH), so on
    # merged-usr hosts the dynamic loader itself was unresolvable, the
    # probe failed, and every "sandboxed" run silently degraded to a plain
    # unsandboxed shell even though the real bwrap command works fine.
    return _probe(_build_bwrap_command("true", network=False))


def _unshare_usable() -> bool:
    if shutil.which("unshare") is None:
        return False
    # -n = new network namespace. Fails without the needed privileges,
    # so the probe (not just which()) decides.
    return _probe(["unshare", "-n", "true"])


def detect_backends() -> dict[str, bool]:
    """Probe which sandbox backends genuinely work on this machine."""
    global _detection_cache
    if _detection_cache is None:
        _detection_cache = {
            BACKEND_BWRAP: _bwrap_usable(),
            BACKEND_UNSHARE: _unshare_usable(),
            # rlimit is always available on POSIX; on Windows preexec_fn
            # does not exist, so there it is genuinely unavailable.
            BACKEND_RLIMIT: os.name == "posix",
        }
    return dict(_detection_cache)


def best_backend() -> str:
    """Strongest backend that actually works here."""
    avail = detect_backends()
    for name in (BACKEND_BWRAP, BACKEND_UNSHARE, BACKEND_RLIMIT):
        if avail.get(name):
            return name
    return BACKEND_RLIMIT  # last resort: plain run, no limits (non-POSIX)


def sandbox_info() -> dict[str, Any]:
    """Human/computer-readable report of real sandbox availability."""
    avail = detect_backends()
    return {
        "bwrap": avail[BACKEND_BWRAP],
        "unshare": avail[BACKEND_UNSHARE],
        "rlimit": avail[BACKEND_RLIMIT],
        "best": best_backend(),
        "notes": {
            "bwrap": ("full container isolation: ro /usr bind, private "
                      "/tmp, optional --unshare-net"),
            "unshare": "network-namespace isolation via `unshare -n`",
            "rlimit": ("no namespace isolation; kernel resource limits "
                       "(CPU/memory/file size) in child process"),
        },
    }


# ---------------------------------------------------------------------------
# Resource limits (preexec_fn, POSIX only)
# ---------------------------------------------------------------------------

def _make_preexec(cpu_limit: int | None,
                  mem_limit_mb: int | None,
                  fsize_limit_mb: int | None):
    """Build a preexec_fn applying real rlimits in the child process.

    Everything that can take a lock (the ``import``, int() conversion of
    model-supplied values) happens HERE, in the parent. preexec_fn runs
    in the forked child of a multi-threaded process: importing there
    needs the import lock, and if another thread held it at fork time the
    child deadlocked forever (the sandboxed command then "hung" until the
    wall-clock timeout).
    """
    import resource  # absent on non-POSIX; callers only use this on POSIX
    limits: list[tuple[int, int]] = []
    if cpu_limit:
        limits.append((resource.RLIMIT_CPU, int(cpu_limit)))
    if mem_limit_mb:
        limits.append((resource.RLIMIT_AS, int(mem_limit_mb) * 1024 * 1024))
    if fsize_limit_mb:
        limits.append((resource.RLIMIT_FSIZE,
                       int(fsize_limit_mb) * 1024 * 1024))
    setrlimit = resource.setrlimit
    # An unprivileged process may not raise its hard limit: requesting
    # (v, v) above an inherited lower hard limit made setrlimit raise in
    # the child, so every run died with SubprocessError. Clamp to it.
    clamped: list[tuple[int, int]] = []
    for which, v in limits:
        try:
            hard = resource.getrlimit(which)[1]
        except (OSError, ValueError):
            hard = resource.RLIM_INFINITY
        if hard != resource.RLIM_INFINITY and hard >= 0:
            v = min(v, hard)
        clamped.append((which, v))
    limits = clamped

    def _preexec() -> None:
        for which, v in limits:
            setrlimit(which, (v, v))
    return _preexec


# ---------------------------------------------------------------------------
# Command construction per backend
# ---------------------------------------------------------------------------

def _build_bwrap_command(command: str, network: bool) -> list[str]:
    argv = [
        "bwrap",
        "--die-with-parent",
        "--unshare-pid",
        "--ro-bind", "/usr", "/usr",
        "--tmpfs", "/tmp",
        "--proc", "/proc",
        "--dev", "/dev",
    ]
    for path in ("/bin", "/sbin", "/lib", "/lib64", "/etc"):
        if os.path.exists(path):
            argv += ["--ro-bind", path, path]
    if not network:
        argv.append("--unshare-net")
    argv += [
        # Clear the inherited environment first: without --clearenv the
        # sandboxed command inherits EVERY secret in the agent's env
        # (API keys included) via bwrap's env passthrough.
        "--clearenv",
        "--setenv", "PATH", "/usr/bin:/bin:/usr/sbin:/sbin",
        "--setenv", "HOME", "/tmp",
    ]
    if os.environ.get("LANG"):
        argv += ["--setenv", "LANG", os.environ["LANG"]]
    argv += [
        "--chdir", "/tmp",
        "--", "sh", "-c", command,
    ]
    return argv


def _build_unshare_command(command: str, network: bool) -> list[str]:
    # unshare only isolates the network namespace; the shell runs the
    # command directly otherwise. When network=True we skip -n entirely
    # (a no-op unshare would add nothing).
    if network:
        return ["sh", "-c", command]
    return ["unshare", "-n", "sh", "-c", command]


def build_command(command: str,
                  network: bool = False,
                  backend: str | None = None) -> tuple[list[str], str]:
    """Return (argv, backend_name) for the strongest usable backend."""
    chosen = backend or best_backend()
    if chosen == BACKEND_BWRAP and detect_backends()[BACKEND_BWRAP]:
        return _build_bwrap_command(command, network), BACKEND_BWRAP
    if chosen == BACKEND_UNSHARE and detect_backends()[BACKEND_UNSHARE]:
        if network:
            return _build_unshare_command(command, network), BACKEND_RLIMIT
        return _build_unshare_command(command, network), BACKEND_UNSHARE
    return ["sh", "-c", command], BACKEND_RLIMIT


# ---------------------------------------------------------------------------
# Execution engine
# ---------------------------------------------------------------------------

# Env allowlist for sandboxed children. The child must NEVER inherit the
# agent's full environment: untrusted code run "sandboxed" could simply
# print every secret-named variable (API keys, tokens) into its output.
_ENV_ALLOWLIST = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ",
                  "TMPDIR", "FULLAGENT_HOME")

# Hard cap on captured output per stream. Spooling to a temp file (not
# communicate()) keeps a `yes`-style command from ballooning agent RAM
# before any downstream clipping could apply.
OUTPUT_CAP_BYTES = 4 * 1024 * 1024


def _sandbox_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
    env.setdefault("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    return env


def _read_capped(fh, cap: int = OUTPUT_CAP_BYTES) -> str:
    """Read a spooled stream, keeping head+tail with a truncation note."""
    try:
        fh.flush()
        size = fh.seek(0, os.SEEK_END)
        if size <= cap:
            fh.seek(0)
            return fh.read().decode("utf-8", "replace")
        head = cap // 2
        fh.seek(0)
        head_bytes = fh.read(head)
        fh.seek(size - (cap - head))
        tail_bytes = fh.read()
        return (head_bytes.decode("utf-8", "replace")
                + f"\n[... output truncated: {size} bytes total, "
                  f"showing first {head} and last {cap - head} ...]\n"
                + tail_bytes.decode("utf-8", "replace"))
    except Exception:
        return ""
    finally:
        try:
            fh.close()
        except Exception:
            pass

def run_sandboxed(command: str,
                  network: bool = False,
                  timeout: float = DEFAULT_TIMEOUT,
                  cpu_limit: int | None = DEFAULT_CPU_LIMIT,
                  mem_limit_mb: int | None = DEFAULT_MEM_LIMIT_MB,
                  fsize_limit_mb: int | None = DEFAULT_FSIZE_LIMIT_MB,
                  backend: str | None = None) -> dict[str, Any]:
    """Run `command` under the best available sandbox, for real.

    Returns a dict with the actual backend used, returncode, stdout,
    stderr, elapsed time, and whether the wall-clock timeout fired.
    Resource limits are enforced in the child for every backend (the
    rlimit floor applies under bwrap/unshare too).
    """
    started = time.time()
    result: dict[str, Any] = {
        "sandbox": None,
        "command": command,
        "network": bool(network),
        "returncode": None,
        "stdout": "",
        "stderr": "",
        "timed_out": False,
        "elapsed": 0.0,
        "error": None,
        "warning": None,
    }
    if not command or not command.strip():
        result["error"] = "empty command"
        return result

    try:
        timeout = float(timeout)
    except (TypeError, ValueError):
        result["error"] = f"invalid timeout: {timeout!r}"
        return result
    if timeout != timeout:  # NaN would make the clamp/timeout meaningless
        result["error"] = "invalid timeout: NaN"
        return result
    timeout = max(MIN_TIMEOUT, min(timeout, MAX_TIMEOUT))
    argv, used = build_command(command, network=network, backend=backend)
    result["sandbox"] = used
    if not network and used == BACKEND_RLIMIT:
        # No namespace backend usable: the command will run with FULL host
        # network + filesystem access under rlimits only. Say so loudly in
        # the result instead of letting "network=False" imply isolation
        # that does not exist on this host.
        result["warning"] = (
            "network isolation requested but no namespace backend "
            "(bwrap/unshare) is usable on this host — command runs under "
            "rlimit ONLY (host network and filesystem NOT isolated)")

    preexec = None
    if os.name == "posix":
        try:
            preexec = _make_preexec(cpu_limit, mem_limit_mb, fsize_limit_mb)
        except (TypeError, ValueError) as e:
            result["error"] = f"invalid resource limit: {e}"
            return result

    import tempfile
    out_fh = tempfile.TemporaryFile()
    err_fh = tempfile.TemporaryFile()
    try:
        proc = subprocess.Popen(
            argv,
            # no stdin: a command that reads it (python, cat, an editor,
            # a y/N prompt) used to grab the agent's TERMINAL — stealing
            # the user's keystrokes and hanging until the timeout.
            stdin=subprocess.DEVNULL,
            # Spool output to temp files: communicate() buffered ALL of it
            # in RAM first (a `yes` for 60s = gigabytes in the agent).
            stdout=out_fh,
            stderr=err_fh,
            env=_sandbox_env(),
            preexec_fn=preexec,
            # Own process group, so a timeout can kill the whole tree.
            **({"start_new_session": True} if os.name == "posix" else {}),
        )
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Kill the whole process group; backgrounded grandchildren
            # (`cmd &`, shell wrappers) must not outlive the timeout.
            try:
                from .tools import _own_group_pgid
                pgid = _own_group_pgid(proc.pid)
                if pgid is not None:
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1)
                except Exception:
                    pass
            result["timed_out"] = True
            result["error"] = (f"timed out after {timeout:g}s "
                               f"(process killed)")
        else:
            result["returncode"] = proc.returncode
        result["stdout"] = _read_capped(out_fh)
        result["stderr"] = _read_capped(err_fh)
    except OSError as e:
        result["error"] = f"failed to start sandboxed process: {e}"
        for fh in (out_fh, err_fh):
            try:
                fh.close()
            except Exception:
                pass
    finally:
        result["elapsed"] = time.time() - started
    return result


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------

def _format_result(res: dict[str, Any]) -> str:
    lines = [
        f"sandbox: {res['sandbox']}",
        f"returncode: {res['returncode']}",
        f"timed_out: {res['timed_out']}",
        f"elapsed: {res['elapsed']:.2f}s",
    ]
    if res.get("warning"):
        lines.append(f"WARNING: {res['warning']}")
    if res["error"]:
        lines.append(f"error: {res['error']}")
    if res["stdout"]:
        lines.append("--- stdout ---")
        lines.append(res["stdout"].rstrip("\n"))
    if res["stderr"]:
        lines.append("--- stderr ---")
        lines.append(res["stderr"].rstrip("\n"))
    # A chatty command must not flood the model's context window.
    from .tools import _clip
    return _clip("\n".join(lines))


def _handle_sandboxed_run(command: str = "",
                          network: bool = False,
                          timeout: float = DEFAULT_TIMEOUT) -> str:
    if isinstance(network, str):
        # bool("false") is True; models often send stringified booleans
        network = network.strip().lower() in ("1", "true", "yes", "y", "on")
    res = run_sandboxed(command, network=bool(network), timeout=timeout)
    return _format_result(res)


def _handle_sandbox_info() -> str:
    info = sandbox_info()
    lines = ["Sandbox backend availability on this machine:"]
    for name in ("bwrap", "unshare", "rlimit"):
        status = "AVAILABLE" if info[name] else "unavailable"
        lines.append(f"  {name:<8} {status}  ({info['notes'][name]})")
    lines.append(f"best backend in use: {info['best']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# register()
# ---------------------------------------------------------------------------

def register(agent: Any) -> None:
    """Wire SandboxedRun / SandboxInfo into an agent (duck-typed)."""
    agent.tools["SandboxedRun"] = Tool(
        name="SandboxedRun",
        description=(
            "Run a shell command inside the strongest available sandbox "
            "on this machine (bubblewrap if present, else network-namespace "
            "isolation via unshare, else subprocess with kernel resource "
            "limits). The result always reports which sandbox was actually "
            "used. network=false (default) isolates the command from the "
            "network when the backend supports it."),
        parameters={"type": "object", "properties": {
            "command": {"type": "string",
                        "description": "shell command to run sandboxed"},
            "network": {"type": "boolean",
                        "description": ("allow network access (default false; "
                                        "only honored where the backend "
                                        "supports it)")},
            "timeout": {"type": "number",
                        "description": "wall-clock seconds before kill "
                                       "(default 60, max 3600)"}},
            "required": ["command"]},
        handler=_handle_sandboxed_run,
        risk=RISK_CONFIRM,
    )
    agent.tools["SandboxInfo"] = Tool(
        name="SandboxInfo",
        description=(
            "Report which sandbox backends are actually available on this "
            "machine (bwrap / unshare / rlimit) and which one SandboxedRun "
            "will use. No command is executed."),
        parameters={"type": "object", "properties": {}},
        handler=_handle_sandbox_info,
        risk=RISK_SAFE,
    )


# ---------------------------------------------------------------------------
# Self-test: everything below genuinely executes
# ---------------------------------------------------------------------------

def _selftest() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        print(("ok   " if cond else "FAIL ") + name
              + (f" — {detail}" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    print("== sandbox self-test (all real executions) ==")

    # --- 1. SandboxInfo: real availability ---------------------------------
    info = sandbox_info()
    print(f"     detected: bwrap={info['bwrap']} unshare={info['unshare']} "
          f"rlimit={info['rlimit']} best={info['best']}")
    check("info has all backends",
          all(k in info for k in ("bwrap", "unshare", "rlimit", "best")))
    check("best matches strongest available",
          (info["bwrap"] and info["best"] == "bwrap")
          or (not info["bwrap"] and info["unshare"]
              and info["best"] == "unshare")
          or (not info["bwrap"] and not info["unshare"]
              and info["best"] == "rlimit"))

    # --- 2. SandboxedRun: real echo ----------------------------------------
    res = run_sandboxed("echo hello")
    check("echo hello returncode 0", res["returncode"] == 0,
          f"rc={res['returncode']} err={res['error']}")
    check("echo hello output real", res["stdout"].strip() == "hello",
          repr(res["stdout"]))
    check("backend honestly reported",
          res["sandbox"] == info["best"],
          f"used={res['sandbox']} best={info['best']}")

    # --- 3. Network isolation (only where a namespace backend exists) ------
    if info["bwrap"] or info["unshare"]:
        argv, used = build_command("true", network=False)
        argv_str = " ".join(argv)
        has_flag = ("--unshare-net" in argv) or ("-n" in argv)
        check("isolation flag really passed", has_flag, argv_str)
        if shutil.which("curl"):
            net = run_sandboxed(
                "curl -s -m 8 -o /dev/null -w '%{http_code}' "
                "https://example.com ; echo \" rc=$?\"",
                network=False, timeout=20)
            out = (net["stdout"] + net["stderr"]).strip()
            unreachable = (net["returncode"] != 0
                           or "000" in out
                           or "rc=6" in out or "rc=7" in out
                           or "rc=28" in out)
            check(f"external curl fails inside {used}", unreachable, out)
        else:
            print("     (curl not installed — flag check above stands)")
    else:
        print("     (no namespace backend here — skipping net test)")

    # --- 4. Resource limits: command exceeding limits is really killed ------
    # CPU: an infinite loop with a 2s CPU cap must be killed by the kernel
    # (signal, well before any wall-clock timeout). The differential proves
    # it: the same loop with NO cpu cap hits the 3s wall timeout instead.
    cpu = run_sandboxed("python3 -c 'while True: pass'",
                        timeout=30, cpu_limit=2, mem_limit_mb=None,
                        fsize_limit_mb=None)
    killed_by_cpu = (cpu["returncode"] in (-9, -24, 137, 152)
                     # -9/137 = SIGKILL (kernel sends it 1s after the
                     # ignored SIGXCPU), -24/152 = SIGXCPU directly;
                     # 137/152 = shell's 128+signum reporting of the same
                     and not cpu["timed_out"]
                     and cpu["elapsed"] < 15)
    check("CPU hog killed by RLIMIT_CPU", killed_by_cpu,
          f"rc={cpu['returncode']} timed_out={cpu['timed_out']} "
          f"elapsed={cpu['elapsed']:.1f}s")
    nocap = run_sandboxed("python3 -c 'while True: pass'",
                          timeout=3, cpu_limit=None, mem_limit_mb=None,
                          fsize_limit_mb=None)
    check("same loop without cap hits wall timeout (differential)",
          nocap["timed_out"] and nocap["returncode"] is None,
          f"rc={nocap['returncode']} timed_out={nocap['timed_out']}")
    # Memory: allocate 300MB with a 64MB address-space cap → nonzero rc.
    mem = run_sandboxed(
        "python3 -c \"x = bytearray(300*1024*1024); print(len(x))\"",
        timeout=30, cpu_limit=None, mem_limit_mb=64,
        fsize_limit_mb=None)
    check("memory hog killed by RLIMIT_AS", mem["returncode"] != 0,
          f"rc={mem['returncode']} out={mem['stdout'][:60]!r}")
    # File size: writing 5MB past a 1MB FSIZE cap → file capped at 1MiB.
    cap_file = "/tmp/sb_fsize_cap_test.bin"
    fsz = run_sandboxed(
        f"head -c 5000000 /dev/zero > {cap_file} 2>/dev/null; "
        f"stat -c %s {cap_file}; rm -f {cap_file}",
        timeout=30, cpu_limit=None, mem_limit_mb=None,
        fsize_limit_mb=1)
    check("file write capped at RLIMIT_FSIZE",
          fsz["stdout"].strip() == "1048576",
          f"rc={fsz['returncode']} size={fsz['stdout'].strip()!r}")

    # --- 5. register() ------------------------------------------------------
    class _FakeAgent:
        pass
    fake = _FakeAgent()
    fake.tools = {}
    register(fake)
    check("register adds both tools",
          "SandboxedRun" in fake.tools and "SandboxInfo" in fake.tools)
    check("tool schemas valid",
          fake.tools["SandboxedRun"].openai_schema()["function"]["name"]
          == "SandboxedRun"
          and fake.tools["SandboxInfo"].openai_schema()["type"]
          == "function")
    check("SandboxedRun handler end-to-end",
          "sandbox:" in _handle_sandboxed_run(command="echo hi")
          and "hi" in _handle_sandboxed_run(command="echo hi"))
    check("SandboxInfo handler end-to-end",
          "bwrap" in _handle_sandbox_info()
          and "best backend" in _handle_sandbox_info())

    print("PASS" if not failures else f"{len(failures)} FAILURES")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_selftest())
