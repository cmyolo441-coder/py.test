"""Upgraded web fetch: better extraction, caching, redirects, JS-heavy detection.

Drop-in improvement over ``tools.web_fetch``. Stdlib only (urllib, html.parser,
hashlib, json). Never imports ``.agent``.

Main entry point::

    fetch_text(url, timeout=20) -> dict

Returns one of::

    {"url": ..., "title": ..., "text": ..., "truncated": bool, "note": ...}
    {"error": "..."}

Errors are always returned as a dict, never raised.

Cache lives at ``~/.fullagent/cache/webfetch/`` (keyed by sha256(url), 5-minute
TTL); ``clear_cache()`` wipes it. Pass ``cache_dir=`` in tests to redirect it.
"""

from __future__ import annotations

import hashlib
import html
import http.client
import ipaddress
import json
import os
import threading
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

__all__ = ["fetch_text", "clear_cache", "register"]

# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

DEFAULT_TIMEOUT = 20
TEXT_CAP = 8_000          # max chars of extracted text kept
MAX_HTML_BYTES = 2_000_000  # download ceiling: never pull more than 2 MB
CACHE_TTL = 300            # seconds (5 minutes)
CACHE_SUBDIR = ("cache", "webfetch")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) FullAgent/1.0"

# Tags whose content is never part of the visible text.
_SKIP_TAGS = frozenset({"script", "style", "nav", "footer", "template",
                        "svg", "noscript"})

# Markers that strongly suggest the page needs a JS-capable browser.
_JS_MARKERS = (
    "enable javascript",
    "javascript is required",
    "javascript required",
    "please enable js",
    "turn on javascript",
    "browser does not support javascript",
    "requires javascript",
    "this site requires javascript",
)


# ---------------------------------------------------------------------------
# HTML -> text extraction
# ---------------------------------------------------------------------------

class _TextExtractor(HTMLParser):
    """HTMLParser that captures the title and visible text, skipping boilerplate.

    ``script``/``style``/``nav``/``footer``/``template``/``svg``/``noscript``
    subtrees are dropped. Everything else is emitted with block-level tags
    producing line breaks so the result stays readable.
    """

    _BLOCK_TAGS = frozenset({
        "p", "div", "section", "article", "header", "main", "h1", "h2", "h3",
        "h4", "h5", "h6", "li", "ul", "ol", "table", "tr", "br", "hr",
        "blockquote", "pre", "figure", "figcaption", "aside", "dd", "dt",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._chunks: list[str] = []

    # -- title -------------------------------------------------------------
    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
        elif tag in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
        elif tag in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self._title_parts.append(data)
        else:
            self._chunks.append(data)

    @property
    def title(self) -> str:
        return _collapse("".join(self._title_parts)).strip()

    @property
    def text(self) -> str:
        return _collapse("".join(self._chunks)).strip()


def _collapse(s: str) -> str:
    """Collapse horizontal whitespace; keep paragraph breaks."""
    # no html.unescape here: the parser runs with convert_charrefs=True,
    # so entities are already decoded — a second pass turned the literal
    # text "&lt;b&gt;" (source "&amp;lt;b&amp;gt;") into "<b>".
    s = re.sub(r"[ \t\r\f\v\u00a0]+", " ", s)
    s = re.sub(r"\n[ \t]*\n+", "\n\n", s)
    s = re.sub(r"[ \t]*\n[ \t]*", "\n", s)
    return s


def _extract(html_text: str) -> tuple[str, str]:
    """Return (title, text) for an HTML document. Never raises."""
    parser = _TextExtractor()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass  # malformed HTML: return whatever we got
    return parser.title, parser.text


# ---------------------------------------------------------------------------
# Charset + content-type handling
# ---------------------------------------------------------------------------

def _detect_charset(raw: bytes, content_type: str) -> str:
    """Best-effort charset: header param -> <meta> tag -> utf-8 fallback."""
    m = re.search(r"charset\s*=\s*['\"]?([\w\-\.]+)", content_type, re.I)
    if m:
        return m.group(1)
    head = raw[:4096].decode("latin-1", errors="replace")
    m = re.search(r'<meta[^>]+charset\s*=\s*["\']?([\w\-\.]+)', head, re.I)
    if m:
        return m.group(1)
    m = re.search(
        r'<meta[^>]+http-equiv\s*=\s*["\']?content-type["\']?[^>]*'
        r'content\s*=\s*["\'][^"\']*charset\s*=\s*([\w\-\.]+)',
        head, re.I)
    if m:
        return m.group(1)
    return "utf-8"


def _is_html_content_type(content_type: str) -> bool:
    ct = (content_type or "").lower()
    return ("html" in ct or "xhtml" in ct or "text/" in ct
            or ct.endswith("+xml"))


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _cache_dir(cache_dir: str | None) -> str:
    if cache_dir:
        return cache_dir
    base = os.environ.get("FULLAGENT_HOME") or os.path.join(os.path.expanduser("~"), ".fullagent")
    return os.path.join(base, *CACHE_SUBDIR)


def _cache_path(url: str, cache_dir: str | None) -> str:
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return os.path.join(_cache_dir(cache_dir), key + ".json")


def _cache_get(url: str, cache_dir: str | None):
    """Return cached result dict on fresh hit, else None. Never raises."""
    try:
        path = _cache_path(url, cache_dir)
        with open(path, "r", encoding="utf-8") as f:
            entry = json.load(f)
        result = entry.get("result")
        if (isinstance(result, dict)
                and time.time() - float(entry.get("fetched_at", 0))
                <= CACHE_TTL):
            return result
    except Exception:
        pass
    return None


def _cache_put(url: str, result: dict, cache_dir: str | None) -> None:
    """Store a successful result. Never raises."""
    try:
        d = _cache_dir(cache_dir)
        os.makedirs(d, exist_ok=True)
        path = _cache_path(url, cache_dir)
        # unique tmp name: two threads fetching the same URL must not
        # interleave writes into one shared tmp file (torn cache entry)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"fetched_at": time.time(), "url": url,
                       "result": result}, f)
        os.replace(tmp, path)
    except Exception:
        pass


def clear_cache(cache_dir: str | None = None) -> int:
    """Delete cached webfetch entries. Returns number of files removed."""
    d = _cache_dir(cache_dir)
    removed = 0
    try:
        for name in os.listdir(d):
            if name.endswith(".json"):
                try:
                    os.unlink(os.path.join(d, name))
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


# ---------------------------------------------------------------------------
# JS-heavy detection
# ---------------------------------------------------------------------------

def _js_heavy(text: str, html_size: int, raw_html: str) -> bool:
    """Heuristic: tiny extracted text from a large doc, or explicit markers."""
    if len(text) < 500 and html_size > 20_000:
        return True
    lowered = raw_html.lower()
    return any(marker in lowered for marker in _JS_MARKERS)


_JS_NOTE = ("note: page may require JavaScript; content may be incomplete")


# ---------------------------------------------------------------------------
# Main fetch
# ---------------------------------------------------------------------------

_METADATA_HOSTS = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "instance-data.ec2.internal",
})


def _host_error(host: str | None) -> str:
    """Return a reason if *host* is not a public internet address."""
    if not host:
        return "URL has no host"
    h = host.strip().strip("[]").rstrip(".").lower()
    if not h:
        return "URL has no host"
    if h in _METADATA_HOSTS:
        return f"blocked cloud-metadata host: {host}"
    try:
        infos = socket.getaddrinfo(h, None, proto=socket.IPPROTO_TCP)
    except (OSError, ValueError):
        # Fail CLOSED: a resolver error must not become "no recorded
        # block" while the real connect re-resolves (second answer may
        # succeed with a private IP — DNS rebinding TOCTOU).
        return f"blocked: could not resolve host {host} (fail-closed)"
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            continue
        if _ip_is_blocked(ip):
            return f"blocked non-public address for {host}: {ip}"
    return ""


def _embedded_ipv4(ip):
    """IPv4 embedded in an IPv6 address, across the transition mechanisms
    that actually reach that IPv4 host: ::ffff:0:0/96 (v4-mapped),
    64:ff9b::/96 (NAT64 well-known), ::/96 (v4-compatible — ::a9fe:a9fe
    is 169.254.169.254 and is_global to ipaddress!), and 2002::/16
    (6to4, IPv4 in bits 16..48)."""
    if ip.version != 6:
        return None
    mapped = ip.ipv4_mapped
    if mapped is not None:
        return mapped
    n = int(ip)
    if ip in ipaddress.ip_network("64:ff9b::/96") \
            or ip in ipaddress.ip_network("::/96"):
        return ipaddress.IPv4Address(n & 0xFFFFFFFF)
    if ip in ipaddress.ip_network("2002::/16"):
        return ipaddress.IPv4Address((n >> 80) & 0xFFFFFFFF)
    return None


def _ip_is_blocked(ip) -> bool:
    """True when connecting to `ip` must be refused by the SSRF guard."""
    # RFC 2544 benchmarking range (198.18.0.0/15) is NOT a host-local
    # address: it is never assigned to a real service, and NAT/gateway
    # runtimes (including this VM's egress gateway) answer DNS with
    # it for public hosts. Blocking it made every fetch fail there.
    # Loopback, RFC1918 private, link-local (incl. 169.254.169.254
    # metadata) and other non-global addresses stay blocked.
    if (ip.version == 4
            and ip in ipaddress.ip_network("198.18.0.0/15")):
        return False
    if not ip.is_global:
        return True
    embedded = _embedded_ipv4(ip)
    if embedded is not None and not (
            embedded.version == 4
            and embedded in ipaddress.ip_network("198.18.0.0/15")) \
            and not embedded.is_global:
        return True
    return False


def _resolve_public_ip(host: str) -> tuple[str | None, str]:
    """Resolve + validate at CONNECT time and return the IP to dial.

    This is the TOCTOU fix: _host_error() checks one DNS answer, then
    urlopen re-resolves and may get another (TTL-0 rebinding). The pinned
    connection classes below dial exactly the validated IP returned here
    (with the original hostname kept for Host/SNI), so check and connect
    can never see different answers. Fail-closed on any error, and on
    ANY non-public address in the answer set (mixed-record smuggling).
    """
    h = (host or "").strip().strip("[]").rstrip(".").lower()
    if not h:
        return None, "URL has no host"
    try:
        infos = socket.getaddrinfo(h, None, proto=socket.IPPROTO_TCP)
    except (OSError, ValueError) as e:
        return None, f"could not resolve host {host} (fail-closed): {e}"
    first: str | None = None
    for info in infos:
        try:
            ip_str = str(info[4][0]).split("%", 1)[0]
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if _ip_is_blocked(ip):
            return None, f"blocked non-public address for {host}: {ip}"
        if first is None:
            first = ip_str
    if first is None:
        return None, f"could not resolve host {host} (fail-closed)"
    return first, ""


# Local interface addresses getaddrinfo can return for a public name via
# /etc/hosts poisoning are covered by _ip_is_blocked (non-global ranges).


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection that dials the validated IP, not a re-resolution."""

    def connect(self):
        ip, err = _resolve_public_ip(self.host)
        if err:
            raise urllib.error.URLError(err)
        self.sock = socket.create_connection(
            (ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS variant: dial the validated IP, keep SNI/cert hostname."""

    def connect(self):
        ip, err = _resolve_public_ip(self.host)
        if err:
            raise urllib.error.URLError(err)
        self.sock = socket.create_connection(
            (ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()
        self.sock = self._context.wrap_socket(
            self.sock, server_hostname=self.host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req, **kw):
        if req.has_proxy():
            # A proxy resolves remotely — local pinning would break it
            # (and the guard already validated the host locally).
            return super().http_open(req, **kw)
        return self.do_open(_PinnedHTTPConnection, req, **kw)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req, **kw):
        if req.has_proxy():
            return super().https_open(req, **kw)
        return self.do_open(_PinnedHTTPSConnection, req, **kw)


class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every redirect hop BEFORE it is requested.

    urllib follows redirects on its own; checking only the final URL
    meant the request to an internal hop (http://127.0.0.1:8080/admin,
    http://169.254.169.254/...) had already been SENT by the time we
    noticed — a blind SSRF even though the body was never read.
    """

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        err = _validate_url(newurl)
        if err:
            raise urllib.error.URLError(f"redirect blocked: {err}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(req, timeout):
    """urlopen with per-hop redirect validation + connect-time IP pinning
    (no check-then-re-resolve TOCTOU between _validate_url and connect)."""
    opener = urllib.request.build_opener(
        _ValidatingRedirectHandler(),
        _PinnedHTTPHandler(),
        _PinnedHTTPSHandler())
    return opener.open(req, timeout=timeout)


def _validate_url(url: object) -> str:
    """Return an error message, or '' if the URL is fetchable."""
    if not isinstance(url, str) or not url.strip():
        return "url must be a non-empty string"
    try:
        parsed = urllib.parse.urlparse(url.strip())
        scheme = parsed.scheme.lower()
        host = parsed.hostname
    except ValueError:
        return f"malformed URL: {url[:80]}"
    if scheme not in ("http", "https"):
        # SSRF guard: no file://, gopher://, or cloud-metadata endpoints
        # reached through exotic schemes.
        return (f"only http(s) URLs are allowed, "
                f"got {scheme or 'no'} scheme")
    blocked = _host_error(host)
    if blocked:
        return f"blocked URL: {blocked}"
    return ""


def fetch_text(url: str, timeout: int = DEFAULT_TIMEOUT,
               cache_dir: str | None = None) -> dict:
    """Fetch *url* and return extracted text.

    Success: ``{"url", "title", "text", "truncated", "note"}`` where ``note``
    is "" unless the page looks JS-heavy or the text was truncated.
    Failure: ``{"error": "..."}``. Never raises.
    """
    err = _validate_url(url)
    if err:
        return {"error": err}
    url = url.strip()

    cached = _cache_get(url, cache_dir)
    if cached is not None:
        return dict(cached)

    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT,
                 "Accept": "text/html,application/xhtml+xml,"
                           "application/xml;q=0.9,text/plain;q=0.8,"
                           "*/*;q=0.5"})
    try:
        with _open(req, timeout) as resp:
            status = getattr(resp, "status", 200)
            if status >= 400:
                return {"error": f"HTTP {status}"}
            final_url = resp.geturl()
            # urllib follows redirects on its own: validate the final hop
            # before reading any body, so an attacker page cannot redirect
            # us to 169.254.169.254 / localhost and leak the response.
            final_err = _validate_url(final_url)
            if final_err:
                return {"error": f"redirect blocked: {final_err}"}
            content_type = resp.headers.get("Content-Type", "")
            # Total deadline, not just per-recv timeout: a drip server
            # (1 byte per socket-timeout window) previously held the
            # fetch open forever, resetting the timer on every chunk.
            deadline = time.monotonic() + max(1.0, float(timeout or 20))
            chunks: list[bytes] = []
            remaining = MAX_HTML_BYTES
            while remaining > 0:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"fetch exceeded total deadline of {timeout}s")
                chunk = resp.read(min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}

    if not _is_html_content_type(content_type):
        return {"error": f"unsupported content type: "
                         f"{content_type or 'unknown'}"}

    charset = _detect_charset(raw, content_type)
    try:
        html_text = raw.decode(charset, errors="replace")
    except (LookupError, UnicodeError):
        html_text = raw.decode("utf-8", errors="replace")

    title, text = _extract(html_text)

    truncated = False
    note = ""
    if len(text) > TEXT_CAP:
        text = text[:TEXT_CAP].rsplit(" ", 1)[0]
        truncated = True
        note = f"note: text truncated at {TEXT_CAP} chars; ask for a " \
               f"specific section to see more"

    if _js_heavy(text, len(html_text), html_text):
        note = (note + "; " if note else "") + _JS_NOTE

    result = {"url": final_url, "title": title, "text": text,
              "truncated": truncated, "note": note}
    _cache_put(url, result, cache_dir)
    return result


# ---------------------------------------------------------------------------
# Agent integration
# ---------------------------------------------------------------------------

def _web_fetch_str(url: str) -> str:
    """String adapter matching tools.web_fetch's return contract."""
    res = fetch_text(url)
    if "error" in res:
        return f"ERROR: {res['error']}"
    head = f"# {res['title']}\n\n" if res.get("title") else ""
    note = f"\n\n({res['note']})" if res.get("note") else ""
    return f"{head}URL: {res['url']}\n\n{res['text']}{note}"


def register(agent) -> None:
    """Swap the agent's ``web_fetch`` handler for the improved implementation.

    Keeps the tool name, description, schema and risk exactly as registered,
    so the LLM-visible contract is unchanged; the handler now extracts better
    (title, no script/style/nav/footer), caches for 5 minutes, follows
    redirects and flags JS-heavy pages. If no ``web_fetch`` tool exists yet,
    registers one under that name.
    """
    from .tools import Tool  # local import: avoids any import-time cycles

    tools = getattr(agent, "tools", None)
    if not isinstance(tools, dict):
        tools = {}
        setattr(agent, "tools", tools)
    existing = tools.get("web_fetch")
    if existing is not None:
        agent.tools["web_fetch"] = Tool(
            existing.name, existing.description, existing.parameters,
            _web_fetch_str, risk=existing.risk)
    else:
        agent.tools["web_fetch"] = Tool(
            "web_fetch", "Fetch a URL and return its text content.",
            {"type": "object", "properties": {"url": {"type": "string"}},
             "required": ["url"]},
            _web_fetch_str)


# ---------------------------------------------------------------------------
# Self-test (no network): python3 -m fullagent.webfetch
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import tempfile
    from pathlib import Path

    _fails = 0

    def check(name: str, cond: bool) -> None:
        global _fails
        print(("PASS" if cond else "FAIL"), "-", name)
        if not cond:
            _fails += 1

    # --- 1. extraction on crafted HTML -------------------------------------
    html_doc = """<!DOCTYPE html><html><head>
    <title>  Test &amp; Page </title>
    <style>body { color: red; }</style>
    <script>var x = 1; document.write('secret-script-text');</script>
    </head><body>
    <nav>Home | About | Contact</nav>
    <main><h1>Hello</h1><p>Visible   paragraph  one.</p>
    <p>Visible paragraph two.</p></main>
    <footer>Copyright 2026 - footer junk</footer>
    </body></html>"""
    title, text = _extract(html_doc)
    check("title captured", title == "Test & Page")
    check("script stripped", "secret-script-text" not in text)
    check("style stripped", "color: red" not in text)
    check("nav stripped", "Home | About" not in text)
    check("footer stripped", "Copyright" not in text)
    check("visible text kept",
          "Hello" in text and "Visible paragraph one." in text
          and "Visible paragraph two." in text)
    check("whitespace collapsed", "paragraph  one" not in text)

    # --- 2. fetch_text end-to-end with mocked urlopen (no network) ---------
    class _FakeHeaders(dict):
        def get(self, k, default=None):
            return super().get(k, default)

    class _FakeResp:
        def __init__(self, body: bytes, final_url: str):
            self._body = body
            self._pos = 0
            self.status = 200
            self.headers = _FakeHeaders(
                {"Content-Type": "text/html; charset=utf-8"})
            self._final = final_url

        def geturl(self):
            return self._final

        def read(self, n=-1):
            # Stream semantics: each read advances (fetch_text reads in
            # chunks now; a stateless stub returned the prefix forever).
            if n == -1:
                chunk = self._body[self._pos:]
            else:
                chunk = self._body[self._pos:self._pos + n]
            self._pos += len(chunk)
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = {"n": 0}
    payload = html_doc.encode("utf-8")

    def _fake_urlopen(req, timeout=None):
        calls["n"] += 1
        full = req.full_url if hasattr(req, "full_url") else str(req)
        return _FakeResp(payload, full + "/final")

    # DNS is fail-closed now: give example.test a fake public answer so
    # the mocked-fetch tests exercise fetch/cache logic, not the resolver.
    _real_gai = socket.getaddrinfo

    def _fake_gai(host, port, *a, **k):
        if host == "example.test":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("93.184.216.34", port or 0))]
        raise socket.gaierror(f"fake DNS: unknown host {host}")

    socket.getaddrinfo = _fake_gai
    real_open = _open
    _open = _fake_urlopen
    try:
        with tempfile.TemporaryDirectory() as d:
            url = "http://example.test/page"
            r1 = fetch_text(url, cache_dir=d)
            check("fetch_text no error", "error" not in r1)
            check("final url from redirect chain",
                  r1.get("url") == url + "/final")
            check("title in result", r1.get("title") == "Test & Page")
            check("text in result",
                  "Visible paragraph one." in r1.get("text", ""))
            check("truncated False on short page",
                  r1.get("truncated") is False)
            check("first call hit network", calls["n"] == 1)

            r2 = fetch_text(url, cache_dir=d)
            check("cache hit on second call (no second urlopen)",
                  calls["n"] == 1 and r2 == r1)

            # cache files exist on disk
            files = list(Path(d).glob("*.json"))
            check("cache file written", len(files) == 1)

            # expired entries are treated as miss
            p = files[0]
            stale = json.loads(p.read_text(encoding="utf-8"))
            stale["fetched_at"] = time.time() - CACHE_TTL - 10
            p.write_text(json.dumps(stale), encoding="utf-8")
            r3 = fetch_text(url, cache_dir=d)
            check("stale entry refetched", calls["n"] == 2
                  and r3.get("title") == "Test & Page")

            check("clear_cache removes entries",
                  clear_cache(cache_dir=d) == 1
                  and list(Path(d).glob("*.json")) == [])
    finally:
        _open = real_open

    # --- 3. JS-heavy detection ---------------------------------------------
    js_html = ("<html><head><title>App</title></head><body>"
               "<div id='root'></div><script src='/bundle.js'></script>"
               "<p>Please enable JavaScript to view this site.</p>"
               "</body></html>")
    t3, x3 = _extract(js_html)
    check("low-text extractor output", len(x3) < 500)
    check("js-heavy via marker",
          _js_heavy(x3, len(js_html), js_html))
    big_html = ("<html><head><title>Big</title></head><body>"
                + "<script>" + "x" * 30000 + "</script>"
                + "<p>Tiny.</p></body></html>")
    tb, xb = _extract(big_html)
    check("js-heavy via low-text+large-html",
          _js_heavy(xb, len(big_html), big_html))
    normal = ("<html><head><title>N</title></head><body>"
              + "<p>" + "word " * 200 + "</p></body></html>")
    tn, xn = _extract(normal)
    check("normal page not flagged", not _js_heavy(xn, len(normal), normal))

    # --- 4. truncation ------------------------------------------------------
    long_html = ("<html><head><title>Long</title></head><body><p>"
                 + "word " * 5000 + "</p></body></html>")
    tl, xl = _extract(long_html)
    check("long text extracted", len(xl) > TEXT_CAP)

    # --- 5. error contract (never raises) -----------------------------------
    e1 = fetch_text("")
    check("empty url -> error dict, no raise",
          e1.get("error") == "url must be a non-empty string")
    e2 = fetch_text("file:///etc/passwd")
    check("file scheme rejected",
          e2.get("error", "").startswith("only http(s) URLs are allowed"))
    _open = lambda *a, **k: (_ for _ in ()).throw(
        OSError("boom"))
    try:
        e3 = fetch_text("http://example.test/", cache_dir=None)
        check("network failure -> error dict, no raise",
              "error" in e3 and "OSError" in e3["error"])
    finally:
        _open = real_open
        socket.getaddrinfo = _real_gai

    print("PASS" if _fails == 0 else "FAIL",
          f"- {_fails} failure(s)")
    raise SystemExit(1 if _fails else 0)
