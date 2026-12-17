"""Controlled, PII-sanitized web search & public page fetch engine for qj-ich-search MCP (stdlib only)."""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any

USER_AGENT = "qj-ich-search/0.1 (+https://github.com/KEGASHI114/opencode)"
DEFAULT_TIMEOUT = 15

PII_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("mobile_phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("id_card", re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("api_key", re.compile(r"sk-(?:basalt|llm)-[A-Za-z0-9_-]{6,}", re.I)),
    ("private_ip", re.compile(r"(?<!\d)(?:10\.\d+\.\d+\.\d+|127\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)(?!\d)")),
    ("signin_sheet", re.compile(r"签到表")),
]

OFFICIAL_SUFFIXES = (".gov.cn", ".gov", "ihchina.cn", "mct.gov.cn", "ct.zj.gov.cn")
MUSEUM_DOMAINS = (
    "dpm.org.cn",
    "chnmuseum.cn",
    "zhejiangmuseum.com",
    "zjnhm.com",
    "museum.org.cn",
    "ncha.gov.cn",
    "unesco.org",
)
ACADEMIC_SUFFIXES = (".edu.cn", ".edu", ".ac.cn")
ORG_SUFFIXES = (".org.cn",)


class QueryBlockedError(PermissionError):
    """Raised when a search query contains PII or restricted internal terms."""


class UnsafeUrlError(PermissionError):
    """Raised when a URL violates SSRF safety rules."""


def validate_query(query: str) -> str:
    """Reject outbound queries containing PII, secrets, or custom deny-regex matches."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    q = re.sub(r"\s+", " ", query).strip()
    if len(q) > 200:
        raise ValueError("query too long (max 200 characters); use concise craft keywords only")
    _check_sensitive(q)
    return q


def _check_sensitive(q: str) -> None:
    for label, pat in PII_PATTERNS:
        if pat.search(q):
            raise QueryBlockedError(
                f"Outbound query blocked ({label}): remove personal information, internal identifiers, or keys before searching."
            )
    extra = os.environ.get("QJ_ICH_SEARCH_DENY_REGEX", "").strip()
    if extra:
        try:
            matched = re.search(extra, q, re.I) is not None
        except re.error as exc:
            raise QueryBlockedError(f"Outbound query blocked: invalid QJ_ICH_SEARCH_DENY_REGEX ({exc}).") from exc
        if matched:
            raise QueryBlockedError("Outbound query blocked by configured internal deny-regex.")


def classify_authority(url: str) -> tuple[str, int]:
    """Return (tier_label, sort_priority) — lower priority ranks higher."""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").strip().lower().rstrip(".")
    except Exception:
        return "general", 5
    if not host:
        return "general", 5
    for d in OFFICIAL_SUFFIXES:
        if d.startswith(".") and host.endswith(d):
            return "official", 0
        if not d.startswith(".") and (host == d or host.endswith("." + d)):
            return "official", 0
    for d in MUSEUM_DOMAINS:
        if host == d or host.endswith("." + d):
            return "museum", 1
    for d in ACADEMIC_SUFFIXES:
        if host.endswith(d):
            return "academic", 2
    for d in ORG_SUFFIXES:
        if host.endswith(d):
            return "organization", 3
    if host == "baike.baidu.com" or host == "wikipedia.org" or host.endswith(".wikipedia.org"):
        return "reference", 4
    return "general", 5


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate that a URL is public http(s) and does not point to loopback/private/link-local hosts."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url must be a non-empty string")
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise UnsafeUrlError(f"Unsupported URL scheme: {parsed.scheme!r} (only http/https allowed)")
    if parsed.username is not None or "\\" in parsed.netloc or "%" in parsed.netloc:
        raise UnsafeUrlError("Invalid authority")
    _check_url_terms(parsed)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        raise UnsafeUrlError(f"Blocked local/internal host: {host!r}")
    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if _is_forbidden_ip(host):
            raise UnsafeUrlError(f"Blocked non-public IP address: {host}")
        return url.strip()

    if resolve_dns:
        _addresses(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    return url.strip()


def _check_url_terms(parsed):
    for value in (parsed.path, parsed.query):
        for _ in range(4):
            decoded = urllib.parse.unquote_plus(value)
            _check_sensitive(decoded)
            if decoded == value:
                break
            value = decoded
        else:
            raise UnsafeUrlError("Excessively encoded URL")


def _addresses(host: str, port: int):
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos or any(_is_forbidden_ip(info[4][0]) for info in infos):
        raise UnsafeUrlError("Non-public destination")
    return infos


def _connect_public(address, timeout, source_address=None):
    # Connect to the exact sockaddr validated above. http.client keeps the DNS
    # hostname for Host, TLS SNI and certificate validation.
    error = None
    for family, socktype, proto, _, addr in _addresses(*address):
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(addr)
            return sock
        except OSError as exc:
            sock.close()
            error = exc
    raise error


class _PublicHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    def _open(self, req, connection):
        if getattr(req, "configured_backend", False):
            return self.do_open(connection, req)
        validate_public_url(req.full_url, resolve_dns=False)

        def pinned(*args, **kwargs):
            client = connection(*args, **kwargs)
            client._create_connection = _connect_public
            return client

        try:
            return self.do_open(pinned, req)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, UnsafeUrlError):
                raise exc.reason from exc
            raise

    def http_open(self, req):
        return self._open(req, http.client.HTTPConnection)

    def https_open(self, req):
        return self._open(req, http.client.HTTPSConnection)


def _open_public(req):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _PublicHandler(), _SafeRedirectHandler())
    return opener.open(req, timeout=DEFAULT_TIMEOUT)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        joined = urllib.parse.urljoin(req.full_url, newurl)
        validate_public_url(joined, resolve_dns=True)
        return super().redirect_request(req, fp, code, msg, headers, joined)


class _DDGLiteParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_link = False
        self._in_snippet = False
        self._cur_url = ""
        self._cur_title: list[str] = []
        self._cur_snip: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        cls = (amap.get("class") or "").split()
        if tag == "a" and "result-link" in cls:
            self._in_link = True
            self._cur_url = amap.get("href") or ""
            self._cur_title = []
        elif tag == "td" and "result-snippet" in cls:
            self._in_snippet = True
            self._cur_snip = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_link:
            self._in_link = False
            title = re.sub(r"\s+", " ", "".join(self._cur_title)).strip()
            href = self._cur_url
            if href.startswith("//"):
                href = "https:" + href
            parsed = urllib.parse.urlsplit(href)
            if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
                qs = urllib.parse.parse_qs(parsed.query)
                if "uddg" in qs:
                    href = qs["uddg"][0]
            if title and href.startswith(("http://", "https://")):
                self.results.append({"title": title, "url": href, "snippet": ""})
        elif tag == "td" and self._in_snippet:
            self._in_snippet = False
            snip = re.sub(r"\s+", " ", "".join(self._cur_snip)).strip()
            if self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snip

    def handle_data(self, data: str) -> None:
        if self._in_link:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snip.append(data)


class _TextExtractor(HTMLParser):
    SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "nav", "footer", "header"})

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif self._skip_depth == 0:
            self.parts.append(data)


def rank_results(raw_results: list[dict[str, str]], *, authoritative_only: bool = False, max_results: int = 6) -> list[dict[str, Any]]:
    enriched: list[tuple[int, int, dict[str, Any]]] = []
    seen_urls: set[str] = set()
    for idx, item in enumerate(raw_results):
        url = (item.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        tier, prio = classify_authority(url)
        if authoritative_only and tier not in ("official", "museum", "academic"):
            continue
        enriched.append(
            (
                prio,
                idx,
                {
                    "title": (item.get("title") or "").strip(),
                    "url": url,
                    "snippet": (item.get("snippet") or "").strip(),
                    "authority_tier": tier,
                },
            )
        )
    enriched.sort(key=lambda x: (x[0], x[1]))
    return [row[2] for row in enriched[:max_results]]


def _search_duckduckgo(query: str) -> list[dict[str, str]]:
    url = "https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query, "kl": "cn-zh"})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9"})
    with _open_public(req) as resp:
        html = resp.read(1_048_576).decode("utf-8", errors="replace")
    parser = _DDGLiteParser()
    parser.feed(html)
    return parser.results


def _search_searxng(query: str, base_url: str) -> list[dict[str, str]]:
    endpoint = base_url.rstrip("/") + "/search?" + urllib.parse.urlencode({"q": query, "format": "json", "language": "zh-CN"})
    req = urllib.request.Request(endpoint, headers={"User-Agent": USER_AGENT})
    # Only the explicitly configured search endpoint may be on the intranet.
    parsed = urllib.parse.urlsplit(base_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment):
        raise UnsafeUrlError("Invalid configured SearXNG endpoint")
    _check_url_terms(urllib.parse.urlsplit(endpoint))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _SafeRedirectHandler(), _PublicHandler())

    # The first request alone uses a standard connection. All redirected requests
    # go through the public-only handler, including same-origin redirects.
    req.configured_backend = True
    with opener.open(req, timeout=DEFAULT_TIMEOUT) as resp:
        payload = json.loads(resp.read(1_048_576).decode("utf-8", errors="replace"))
    return [
        {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
        for r in payload.get("results", [])
        if isinstance(r, dict)
    ]


def search_craft_background(
    query: str,
    *,
    max_results: int = 6,
    authoritative_only: bool = False,
) -> dict[str, Any]:
    clean_q = validate_query(query)
    max_results = max(1, min(int(max_results), 15))
    provider = os.environ.get("QJ_ICH_SEARCH_PROVIDER", "duckduckgo").strip().lower()
    if provider in ("disabled", "off", "none"):
        return {
            "query": clean_q,
            "provider": "disabled",
            "disabled": True,
            "message": "Outbound web search is disabled by environment policy (QJ_ICH_SEARCH_PROVIDER=disabled).",
            "results": [],
        }
    if provider == "searxng":
        base = os.environ.get("QJ_ICH_SEARXNG_URL", "").strip()
        if not base:
            raise RuntimeError("QJ_ICH_SEARXNG_URL must be set when QJ_ICH_SEARCH_PROVIDER=searxng")
        raw = _search_searxng(clean_q, base)
    elif provider == "duckduckgo":
        raw = _search_duckduckgo(clean_q)
    else:
        raise ValueError(f"Unsupported QJ_ICH_SEARCH_PROVIDER: {provider!r}")

    ranked = rank_results(raw, authoritative_only=authoritative_only, max_results=max_results)
    return {"query": clean_q, "provider": provider, "count": len(ranked), "results": ranked}


def fetch_public_page(url: str, *, max_chars: int = 6000) -> dict[str, Any]:
    provider = os.environ.get("QJ_ICH_SEARCH_PROVIDER", "duckduckgo").strip().lower()
    if provider in ("disabled", "off", "none"):
        return {"url": url, "disabled": True, "message": "Outbound page fetch is disabled by policy.", "text": ""}
    safe_url = validate_public_url(url, resolve_dns=False)
    max_chars = max(500, min(int(max_chars), 20000))
    req = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9"})
    with _open_public(req) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        raw = resp.read(1_048_576)
        charset = resp.headers.get_content_charset() or "utf-8"
        final_url = resp.geturl()
    text_raw = raw.decode(charset, errors="replace")
    if "html" in ctype or "<html" in text_raw[:512].lower():
        ext = _TextExtractor()
        ext.feed(text_raw)
        title = re.sub(r"\s+", " ", ext.title).strip()
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in "".join(ext.parts).splitlines()]
        body = "\n".join(ln for ln in lines if ln)
    else:
        title = ""
        body = text_raw
    tier, _ = classify_authority(final_url)
    return {
        "url": final_url,
        "authority_tier": tier,
        "title": title,
        "truncated": len(body) > max_chars,
        "text": body[:max_chars],
    }
