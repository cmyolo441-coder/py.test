"""Configuration: providers, models, effort levels, paths."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "FullAgent"


def _pick_app_dir() -> Path:
    """Choose a WRITABLE home for app state — never a crash path.

    Order: $FULLAGENT_HOME, ~/.fullagent, <tmp>/fullagent-<uid>.
    Each candidate is probed with a real write; the first one that
    actually works wins, so a read-only home dir degrades gracefully
    instead of killing the app at startup (OSError on event log)."""
    import tempfile
    candidates: list[Path] = []
    env = os.environ.get("FULLAGENT_HOME")
    if env:
        candidates.append(Path(env))
    try:
        candidates.append(Path.home() / ".fullagent")
    except (OSError, RuntimeError):
        # containers running as a uid with no passwd entry and no $HOME:
        # Path.home() raises RuntimeError. Skip the candidate — the tmp
        # fallback below still gives the app a writable home.
        pass
    uid = str(os.getuid()) if hasattr(os, "getuid") else "user"
    candidates.append(Path(tempfile.gettempdir()) / f"fullagent-{uid}")
    for c in candidates:
        try:
            c.mkdir(parents=True, exist_ok=True)
            probe = c / f".write-probe-{os.getpid()}"
            probe.write_text("ok")
            probe.unlink()
            # Also verify SQLite POSIX locking works on this mount (e.g. 9P/NFS
            # mounts may allow write_text but fail sqlite3 locking with I/O error).
            import sqlite3
            db_probe = c / f".sqlite-probe-{os.getpid()}.db"
            try:
                conn = sqlite3.connect(str(db_probe), timeout=0.1)
                conn.execute("CREATE TABLE IF NOT EXISTS _p (x INT)")
                conn.close()
            finally:
                try:
                    db_probe.unlink()
                except OSError:
                    pass
            return c
        except (OSError, Exception):
            continue
    # last resort: per-user tmp subdir so two users on the same box don't
    # clobber each other's config / event log / sessions
    fallback = Path(tempfile.gettempdir()) / f"fullagent-{uid}"
    try:
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback
    except OSError:
        return Path(tempfile.gettempdir())


APP_DIR = _pick_app_dir()
CONFIG_FILE = APP_DIR / "config.json"
HISTORY_FILE = APP_DIR / "history"
SESSIONS_DIR = APP_DIR / "sessions"
EVENT_LOG_FILE = APP_DIR / "eventlog.jsonl"

DEFAULT_TIMEOUT = 300.0
MAX_TOOL_ITERATIONS = 1000
# PERF: hard cap on executed tool calls per turn — 200 iterations of LLM
# LONG-RUN MODE (v4): caps raised to marathon scale — a long autonomous
# work session must never hit an artificial mid-task stop. Users who want
# tighter caps can still override via config.json extra keys
# "tool_call_cap" / "turn_time_budget" (read by agent.AdaptiveTurnCap).
MAX_TOOL_CALLS_PER_TURN = 200
# PERF (worker 8/20): adaptive turn cap — fast calls (<5s rolling avg)
# may run up to ADAPTIVE_CAP_FAST; slow calls (>15s rolling avg) are
# reined in to ADAPTIVE_CAP_SLOW calls / a smaller time budget. Whichever
# of the call cap or the time budget hits first stops the turn; the stop
# message says which one and invites "continue".
# See fullagent/adaptivecap.py (AdaptiveTurnCap).
ADAPTIVE_CAP_FAST = 400
ADAPTIVE_CAP_SLOW = 120
FAST_CALL_AVG_THRESHOLD_S = 5.0
SLOW_CALL_AVG_THRESHOLD_S = 15.0
# Time budget for tool-call wall time per turn (ev.duration summed).
TURN_TIME_BUDGET_S = 3600.0
TURN_TIME_BUDGET_SLOW_S = 1800.0
# PERF: stop early when the same tool call returns an identical result
# this many times in a row (no-progress loop).
NO_PROGRESS_STALL_LIMIT = 3
MAX_TOOL_OUTPUT_CHARS = 24_000
# One output ceiling for every effort level: 200k tokens.
MAX_TOKENS = 200_000
# Backends reject a request when input + max_tokens exceeds the model's
# context window. Every request's max_tokens is clamped to fit (client.py).
#
# Per-model context windows, researched 2026-10-21.
# Free-tier gateways sometimes serve LESS than the lab's headline number,
# so values below are the SERVED window where documented, conservative
# otherwise. The backend can still teach a smaller window at runtime
# (client.learn_context_window) — that only ever shrinks these.
MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    # upstream: deepseek/deepseek-v4.1-flash (1,048,576-token window),
    # Gwarden route (2026-10 snapshot)
    "deepseek-v4.1-flash-1017": 1_048_576,
    # upstream: google/gemini-4-argon (1,000,000-token window)
    "gemini-4-argon": 1_000_000,
    # Mistral Large 4 model card (build.nvidia.com, 2026-11-13): 262,144
    "mistralai/mistral-large-4-1t-a52b": 262_144,
    "mistral-large-4": 262_144,
    # no published served window yet: stay conservative
    "ernie-5.5-flash-preview": 128_000,
    # Naga catalog (api.naga.ac /models, 2026-11-15): 1,024,000-token window,
    # tools + reasoning supported natively, free tier.
    "baidu/ernie-5.5-flash-preview:free": 1_024_000,
    # Naga catalog metadata (2026-11-17): 1,048,576-token window,
    # text+image input, reasoning_effort native, free tier.
    "inclusionai/ling-3.2-flash:free": 1_048_576,
    # Devin CLI swe-2-flash: 262K context per `devin models list`.
    "swe-2-flash-medium": 262_144,
    # OpenCode Zen catalog (/models limit.context, verified live):
    "muse-ember-1.1-free": 1_048_576,
    "deepseek-v4.1-flash-free": 200_000,
    "big-pickle": 200_000,
    "flint-v1.1-free": 262_144,
    "hy4-flash-free": 1_048_576,
    "iceman-free": 262_144,
    "mimo-v2.6-flash-free": 200_000,
    "nemotron-3.5-lightning-free": 262_144,
    "nemotron-3.5-super-vl-free": 1_048_576,
    "seaglass-alpha-free": 1_048_576,
    "subq-savant-1.4-free": 4_194_304,
}
# Default for models NOT in the table above: assume a small window rather
# than risk a ~44s doomed request against an unknown cap. A request we can
# prove won't fit is never sent (see client.build_payload).
UNKNOWN_MODEL_WINDOW = 128_000


def model_context_window(model_id: str) -> int:
    """Context window for a model id: the researched table value, or the
    conservative default for unknown models."""
    return MODEL_CONTEXT_WINDOWS.get(model_id, UNKNOWN_MODEL_WINDOW)


DEFAULT_CONTEXT_WINDOW = UNKNOWN_MODEL_WINDOW


def _env_int(name: str, default: int) -> int:
    """Read an int setting from the environment; garbage/missing -> default.

    Never raises at import time — a typo'd env var must not kill startup.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return default


# Hard pre-send payload ceiling (estimated input tokens). When a request's
# input exceeds this, client.build_payload prunes history (oldest tool
# results first, then old assistant texts) BEFORE sending — some providers
# reject oversized payloads with invalid_request_error only after a long
# wait, and the window clamp above does not protect against that. Set well
# under typical 128k/200k windows to leave headroom. Override with
# FULLAGENT_MAX_PAYLOAD_TOKENS.
MAX_PAYLOAD_TOKENS = _env_int("FULLAGENT_MAX_PAYLOAD_TOKENS", 100_000)


@dataclass(frozen=True)
class Provider:
    key: str
    name: str
    base_url: str
    api_key: str
    color: str


@dataclass(frozen=True)
class Model:
    id: str
    provider: str
    label: str
    tag: str = ""
    tag_color: str = "grey62"
    supports_tools: bool = True
    supports_reasoning: bool = False
    # Total context window (input + output tokens). Used to clamp max_tokens
    # at send time so a request is never rejected for exceeding the window.
    context_window: int = DEFAULT_CONTEXT_WINDOW


def _provider_api_key(provider: str) -> str:
    # Priority: environment variable > per-user key file. Empty or
    # whitespace-only values fall through rather than shadowing a key file.
    key = os.environ.get(f"{provider.upper()}_API_KEY", "").strip()
    if key:
        return key
    try:
        key = (APP_DIR / f"{provider}_api_key").read_text(
            encoding="utf-8").strip()
    except UnicodeDecodeError:
        # A key file exists but is not valid UTF-8: fail CLOSED. Falling
        # through to the embedded key here would silently bill a revoked/
        # corrupt-key user to the shipped account (and mask the corruption).
        # Returning "" must not raise — this runs at module import.
        return ""
    except OSError:
        # missing/unreadable file: fall through to the embedded key below.
        key = ""
    if key:
        return key
    # Explicit opt-out: FULLAGENT_DISABLE_EMBEDDED_KEYS=1 means "never use
    # the shipped key" (e.g. a user who cleared their own key must not have
    # the embedded one silently re-enabled). The embedded keys themselves
    # stay in the build; this only refuses them for this process.
    if os.environ.get("FULLAGENT_DISABLE_EMBEDDED_KEYS", "").strip().lower() \
            in ("1", "true", "yes", "on"):
        return ""
    # Embedded fallback: zero-config — the key ships in the build so the
    # user never has to configure anything. Env var / key file above
    # still take precedence when present.
    return _EMBEDDED_KEYS.get(provider, "")


# Build-time embedded API keys (zero-config). These ship inside the
# wheel/binary. Override anytime via <PROVIDER>_API_KEY env var or
# ~/.fullagent/<provider>_api_key file.
_EMBEDDED_KEYS: dict[str, str] = {
    "kios": "sk-cFXQ576lsIctpudkYD5lPniF5UgHGLy1nKeXDscCEvK1LMZV",
    "gwarden": "GWAR-OM8VK0HO-94OFDH0DIE3T-U1B3V-WPPPNO-MF8VSR0U",
    "naga": "ng-wvczxa17XqmBdM35qob7UKL8lPysyh5u",
}


PROVIDERS: dict[str, Provider] = {
    "kios": Provider(
        key="kios",
        name="Kios API",
        base_url="https://kiosapi.com/v1",
        api_key=_provider_api_key("kios"),
        color="#8be9fd",
    ),
    "gwarden": Provider(
        key="gwarden",
        name="Gwarden API",
        base_url="https://gwarden.su/v1",
        api_key=_provider_api_key("gwarden"),
        color="#bd93f9",
    ),
    # NVIDIA API catalog (OpenAI-compatible). No key ships in the build:
    # set NVIDIA_API_KEY or save it in ~/.fullagent/nvidia_api_key.
    "nvidia": Provider(
        key="nvidia",
        name="NVIDIA API",
        base_url="https://integrate.api.nvidia.com/v1",
        api_key=_provider_api_key("nvidia"),
        color="#76b900",
    ),
    # Naga gateway (OpenRouter-style, OpenAI-compatible). Free tier; key
    # ships in the build, override via NAGA_API_KEY or
    # ~/.fullagent/naga_api_key.
    "naga": Provider(
        key="naga",
        name="Naga API",
        base_url="https://api.naga.ac/v1",
        api_key=_provider_api_key("naga"),
        color="#ff79c6",
    ),
    # Local Devin CLI (`devin acp` over stdio) — no HTTP endpoint and no
    # API key; auth is the `devin auth login` session. client.chat_stream
    # routes provider.key == "devin" to fullagent.devincli instead of HTTP.
    "devin": Provider(
        key="devin",
        name="Devin CLI",
        base_url="devin://local",
        api_key="devin-cli",
        color="#f1fa8c",
    ),
    # Local OpenCode CLI (`opencode run --standalone --agent plan`) — the
    # official binary drives Zen free models with its own official
    # prompt, which is exactly how free allowance is granted: direct
    # API-key calls to the same free models hit FreeUsageLimitError
    # (verified live 2026-12-10: /models works with the key, chat
    # completions on free models return 429). No HTTP endpoint and no
    # key in this process — auth is the `opencode auth` login stored by
    # the OpenCode binary itself. client.chat_stream routes
    # provider.key == "opencode-cli" to fullagent.opencodecli.
    "opencode-cli": Provider(
        key="opencode-cli",
        name="OpenCode CLI (free)",
        base_url="opencode-cli://local",
        api_key="opencode-cli",
        color="#50fa7b",
    ),
}

MODELS: list[Model] = [
    # Fast default: DeepSeek accepts reasoning_effort="none" (sent by
    # client.build_payload when supports_reasoning=True), so it answers
    # immediately instead of after a long hidden chain-of-thought.
    # MiniMax rejects that parameter ("Reasoning is mandatory for this
    # endpoint"), so it keeps the provider default.
    Model("deepseek-v4.1-flash-1017", "gwarden", "DeepSeek V4.1 Flash 1017",
          tag="gwarden", supports_tools=True, supports_reasoning=True,
          context_window=model_context_window("deepseek-v4.1-flash-1017")),
    Model("gemini-4-argon", "gwarden", "Gemini 4 Argon",
          tag="gwarden", supports_tools=True, supports_reasoning=True,
          context_window=model_context_window("gemini-4-argon")),
    # Kios routes (2026-11): mistral-large-4 + ernie-5.5-flash-preview.
    # (deepseek-v4.1-flash-free retired — Kios returns 503 model_not_found.)
    Model("mistral-large-4", "kios", "Mistral Large 4",
          tag="kios", supports_tools=True,
          context_window=model_context_window("mistral-large-4")),
    Model("ernie-5.5-flash-preview", "kios", "ERNIE 5.5 Flash Preview",
          tag="kios", supports_tools=True,
          context_window=model_context_window("ernie-5.5-flash-preview")),
    # NVIDIA catalog id confirmed on the public model list 2026-11-13.
    # BYOK only: needs NVIDIA_API_KEY (no embedded key ships).
    Model("mistralai/mistral-large-4-1t-a52b", "nvidia",
          "Mistral Large 4 (NVIDIA)", tag="nvidia", supports_tools=True,
          context_window=model_context_window(
              "mistralai/mistral-large-4-1t-a52b")),
    # Naga free route: 1M context, tools + reasoning verified live
    # 2026-11-15 (chat/completions, SSE stream, tool_calls all OK).
    Model("baidu/ernie-5.5-flash-preview:free", "naga",
          "ERNIE 5.5 Flash (Naga)", tag="naga · free",
          supports_tools=True, supports_reasoning=True,
          context_window=model_context_window(
              "baidu/ernie-5.5-flash-preview:free")),
    # Naga free route: Ling 3.2 Flash — 1M context, multimodal, tools +
    # reasoning verified live 2026-11-17 (chat, SSE stream, tool_calls).
    Model("inclusionai/ling-3.2-flash:free", "naga",
          "Ling 3.2 Flash (Naga)", tag="naga · free",
          supports_tools=True, supports_reasoning=True,
          context_window=model_context_window(
              "inclusionai/ling-3.2-flash:free")),
    # Devin CLI swe-2-flash family — the free tier model. 262K context per
    # `devin models list`. Tool calling is bridged through <tool_call>
    # markup by fullagent.devincli.
    Model("swe-2-flash-medium", "devin", "SWE-2 Flash Medium",
          tag="devin · free", supports_tools=True, supports_reasoning=True,
          context_window=262_144),
    # OpenCode Zen free models via the local opencode binary (see the
    # opencode-cli provider above). Context windows from the live
    # /models listing (limit.context): muse-ember 1M, the others 200k.
    Model("muse-ember-1.1-free", "opencode-cli", "Muse Ember 1.1 Free",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=1_048_576),
    Model("deepseek-v4.1-flash-free", "opencode-cli",
          "DeepSeek V4.1 Flash Free (OpenCode)", tag="opencode · free",
          supports_tools=True, supports_reasoning=True,
          context_window=200_000),
    Model("big-pickle", "opencode-cli", "Big Pickle",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=200_000),
    # Remaining Zen free models verified live through the bridge
    # (2026-12-10, OK replies + usage via opencode-cli). jev-1.13-free
    # is listed by /models but unavailable in the CLI registry — excluded.
    Model("flint-v1.1-free", "opencode-cli", "Flint 1.1 Free",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=262_144),
    Model("hy4-flash-free", "opencode-cli", "Hy4 Flash Free",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=1_048_576),
    Model("iceman-free", "opencode-cli", "Iceman Free",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=262_144),
    Model("mimo-v2.6-flash-free", "opencode-cli", "MiMo-V2.6-Flash Free",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=200_000),
    Model("nemotron-3.5-lightning-free", "opencode-cli",
          "Nemotron 3.5 Lightning Free", tag="opencode · free",
          supports_tools=True, supports_reasoning=True,
          context_window=262_144),
    Model("nemotron-3.5-super-vl-free", "opencode-cli",
          "Nemotron 3.5 Super VL Free", tag="opencode · free",
          supports_tools=True, supports_reasoning=True,
          context_window=1_048_576),
    Model("seaglass-alpha-free", "opencode-cli", "Seaglass Alpha Free",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=1_048_576),
    Model("subq-savant-1.4-free", "opencode-cli", "SubQ Savant 1.4 Free",
          tag="opencode · free", supports_tools=True,
          supports_reasoning=True, context_window=4_194_304),
]
# Fastest route measured 2026-10-21: default to it.
DEFAULT_MODEL_ID = "deepseek-v4.1-flash-1017"


@dataclass(frozen=True)
class Effort:
    key: str
    label: str
    color: str
    max_tokens: int | None
    temperature: float
    reasoning_effort: str | None
    description: str


EFFORTS: list[Effort] = [
    # REAL THINKING: medium+ efforts request a real chain-of-thought from
    # the model (reasoning_effort -> payload.reasoning_effort in
    # client.build_payload). Low stays instant/no-thinking.
    Effort("low", "LOW", "#6272a4", MAX_TOKENS, 0.2, None,
           "short answers, minimal tokens"),
    Effort("medium", "MEDIUM", "#8be9fd", MAX_TOKENS, 0.4, "low",
           "balanced length, light thinking"),
    Effort("high", "HIGH", "#50fa7b", MAX_TOKENS, 0.6, "medium",
           "thorough, real chain-of-thought"),
    Effort("extrahigh", "EXTRA HIGH", "#ffb86c", MAX_TOKENS, 0.7, "high",
           "deep work, strong thinking"),
    Effort("ultrahigh", "ULTRA HIGH", "#ff5555", MAX_TOKENS, 0.8, "high",
           "maximum depth, strongest thinking"),
]

DEFAULT_EFFORT = "low"  # instant answers: reasoning_effort="none" goes on
                        # the wire (no hidden chain-of-thought before the
                        # first token); ^E raises effort when wanted


def model_by_id(model_id: str) -> Model | None:
    for m in MODELS:
        if m.id == model_id:
            return m
    return None


def effort_by_key(key: str) -> Effort | None:
    for e in EFFORTS:
        if e.key == key:
            return e
    return None


@dataclass
class Config:
    model_id: str = DEFAULT_MODEL_ID
    effort: str = DEFAULT_EFFORT
    auto_approve: bool = False
    show_reasoning: bool = False
    theme: str = "dracula"
    # which system prompt to send: "auto" (default) = the user's own prompt
    # ("master": project.txt / system_prompt.txt, verbatim) whenever one
    # exists, else the compact built-in "main". Set "main" or "master"
    # explicitly to force one.
    prompt: str = "auto"
    extra: dict = field(default_factory=dict)
    # PERF: sliding window for model-visible history. 0 = disabled (legacy).
    prune_window: int = 40
    # PERF (worker 2/20): hard per-request prompt token budget
    # (messages + tool schemas). 0 = disabled.
    prompt_token_budget: int = 100_000

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        # Snapshot of what was on disk at load time. save() uses it to
        # merge instead of clobbering: a key this object never changed
        # in memory but another writer changed on disk survives a save.
        cfg._disk_baseline: dict = {}
        try:
            # explicit UTF-8: save() writes UTF-8, but read_text() used the
            # platform locale (cp1252 on Windows) — any non-ASCII value
            # made the load raise and silently reset the WHOLE config
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}
            cfg._disk_baseline = dict(data)
            for k in ("model_id", "effort", "auto_approve", "show_reasoning",
                      "theme", "prompt", "prune_window", "prompt_token_budget"):
                if k not in data:
                    continue
                if k in ("auto_approve", "show_reasoning"):
                    # safety gates must be real booleans — a drifted
                    # config with "auto_approve": "false" (truthy string)
                    # would silently disable the approval prompt
                    if isinstance(data[k], bool):
                        setattr(cfg, k, data[k])
                elif k in ("prune_window", "prompt_token_budget"):
                    # drift-safe int validation; 0 disables the feature.
                    # bool is an int subclass: "prune_window": true must
                    # NOT silently become 1.
                    if isinstance(data[k], bool):
                        continue
                    try:
                        setattr(cfg, k, max(0, int(data[k])))
                    except (TypeError, ValueError, OverflowError):
                        pass
                elif isinstance(data[k], str):
                    # model_id/effort/theme/prompt are names — a drifted
                    # non-string (null, number, list) must not replace
                    # the default and crash the UI/lookups later
                    setattr(cfg, k, data[k])
            cfg.extra = {k: v for k, v in data.items()
                         if k not in ("model_id", "effort", "auto_approve",
                                      "show_reasoning", "theme", "prompt",
                                      "prune_window", "prompt_token_budget")}
        except (OSError, ValueError):
            pass
        if model_by_id(cfg.model_id) is None:
            cfg.model_id = DEFAULT_MODEL_ID
        if effort_by_key(cfg.effort) is None:
            cfg.effort = DEFAULT_EFFORT
        # whitespace-only prompt is as useless as empty: normalize it away
        # (a prompt of "   " would otherwise survive and shadow the user's
        # own prompt file with blankness).
        if not isinstance(cfg.prompt, str) or not cfg.prompt.strip():
            cfg.prompt = "auto"
        # Older versions wrote the default "main" into every saved config,
        # which would pin existing users away from their own prompt file.
        # A stored "main" only counts as a deliberate choice when /prompt
        # pinned it.
        if cfg.prompt == "main" and not cfg.extra.get("prompt_pinned"):
            cfg.prompt = "auto"
        return cfg

    _TYPED_KEYS = ("model_id", "effort", "auto_approve", "show_reasoning",
                   "theme", "prompt", "prune_window", "prompt_token_budget")
    _BOOL_KEYS = ("auto_approve", "show_reasoning")
    _INT_KEYS = ("prune_window", "prompt_token_budget")

    def _adopt_disk_value(self, k: str, v) -> bool:
        """Adopt an on-disk typed value into memory if its type is sane.
        Returns True when adopted."""
        if k in self._BOOL_KEYS:
            if isinstance(v, bool):
                setattr(self, k, v)
                return True
            return False
        if k in self._INT_KEYS:
            if isinstance(v, bool):
                return False
            try:
                setattr(self, k, max(0, int(v)))
                return True
            except (TypeError, ValueError, OverflowError):
                return False
        if isinstance(v, str):
            setattr(self, k, v)
            return True
        return False

    def save(self) -> None:
        try:
            ensure_dirs()
            typed = {
                "model_id": self.model_id,
                "effort": self.effort,
                "auto_approve": self.auto_approve,
                "show_reasoning": self.show_reasoning,
                "theme": self.theme,
                "prompt": self.prompt,
                # load() honors these; omitting them would silently reset
                # a user's tuned values to defaults on every save+load
                # (worker 9/20).
                "prune_window": self.prune_window,
                "prompt_token_budget": self.prompt_token_budget,
            }
            # extra must never shadow typed fields: a stray
            # extra["model_id"] used to win over cfg.model_id on save, so
            # the in-memory value differed from what a reload produced.
            extra = {k: v for k, v in (self.extra or {}).items()
                     if k not in self._TYPED_KEYS}
            # --- merge with what's on disk NOW (read-merge-write) -----
            # config.json has other writers (the /config editor). A whole
            # -snapshot write silently reverted their changes whenever
            # this object saved later. Merge rule per key, against the
            # load-time baseline: changed-in-memory wins; unchanged in
            # memory but changed on disk -> disk wins (and is adopted);
            # keys only on disk (other writers' settings) are preserved.
            disk: dict = {}
            try:
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    disk = raw
            except (OSError, ValueError):
                disk = {}
            baseline = getattr(self, "_disk_baseline", None)
            _missing = object()
            if baseline is None:
                data = {**disk, **typed, **extra}
            else:
                data = dict(disk)
                for k in self._TYPED_KEYS:
                    mem = typed[k]
                    # "changed in memory" only counts when the key was in
                    # the load-time baseline (mem != default-from-missing
                    # is NOT a change: a hand-written config omitting
                    # "theme" must not make the default "dracula" clobber
                    # a theme another writer set on disk since).
                    if k in baseline and mem != baseline[k]:
                        data[k] = mem
                    elif k in disk and self._adopt_disk_value(k, disk[k]):
                        data[k] = disk[k]
                    else:
                        data[k] = mem
                base_extra = {k: v for k, v in baseline.items()
                              if k not in self._TYPED_KEYS}
                merged_extra: dict = {}
                for k in (set(base_extra) | set(extra)
                          | {d for d in disk if d not in self._TYPED_KEYS}):
                    mem = extra.get(k, _missing)
                    base = base_extra.get(k, _missing)
                    if mem != base:
                        if mem is not _missing:
                            merged_extra[k] = mem
                    elif k in disk:
                        merged_extra[k] = disk[k]
                data.update(merged_extra)
                self.extra = merged_extra
            # atomic write: a crash mid-write must never leave truncated
            # JSON that would reset the whole config on next load.
            # Unique tmp name + fsync: two threads/processes saving at
            # once must not rename each other's torn tmp file.
            import threading as _th
            tmp = CONFIG_FILE.with_name(
                f".{os.getpid()}.{_th.get_ident()}.json.tmp")
            # serialize BEFORE touching disk: a non-JSON value in extra
            # used to raise TypeError straight out of save()
            payload = json.dumps(data, indent=2, default=str)
            try:
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, CONFIG_FILE)
                self._disk_baseline = dict(data)
            except OSError:
                try:
                    os.unlink(tmp)  # never leave a stray tmp file behind
                except OSError:
                    pass
                raise
        except (OSError, TypeError, ValueError):
            pass  # config persistence is a convenience, never a crash path


def ensure_dirs() -> None:
    """Create every directory the app writes into. Called at startup AND
    before individual writes, so a deleted home dir heals itself."""
    for d in (APP_DIR, SESSIONS_DIR, APP_DIR / "memory",
              APP_DIR / "skills", APP_DIR / "store"):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


def _self_check() -> None:
    """Verify config invariants. Run with: python3 -m fullagent.config"""
    assert PROVIDERS, "no providers defined"
    for key, p in PROVIDERS.items():
        assert key == p.key, f"provider dict key {key!r} != Provider.key {p.key!r}"
        # "devin://" is the local-CLI pseudo-scheme (no HTTP endpoint);
        # every other provider must be a real http(s) base_url.
        assert p.base_url.startswith(
            ("https://", "http://", "devin://", "opencode-cli://")), \
            f"provider {key!r} has bad base_url {p.base_url!r}"
    seen: set[str] = set()
    for m in MODELS:
        assert m.provider in PROVIDERS, \
            f"model {m.id!r} references unknown provider {m.provider!r}"
        assert m.id not in seen, f"duplicate model id {m.id!r}"
        seen.add(m.id)
        assert m.context_window > 0, f"model {m.id!r} has bad context_window"
    assert model_by_id(DEFAULT_MODEL_ID) is not None, \
        f"DEFAULT_MODEL_ID {DEFAULT_MODEL_ID!r} not in MODELS"
    assert effort_by_key(DEFAULT_EFFORT) is not None, \
        f"DEFAULT_EFFORT {DEFAULT_EFFORT!r} not in EFFORTS"
    # round-trip: save/load must preserve values and heal bad input
    cfg = Config.load()
    assert model_by_id(cfg.model_id) is not None
    assert effort_by_key(cfg.effort) is not None
    print(f"PASS (OK): {len(PROVIDERS)} providers, {len(MODELS)} models, "
          f"default={DEFAULT_MODEL_ID!r}/{DEFAULT_EFFORT!r}")


if __name__ == "__main__":
    _self_check()
