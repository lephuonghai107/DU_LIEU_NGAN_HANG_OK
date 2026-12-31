from __future__ import annotations

import hashlib
import io
import re
import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

# Some bank WAFs reject non-browser agents on disclosure PDFs; identify as a
# browser but keep request rate low and respect robots.txt.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
MAX_BYTES = 60 * 1024 * 1024


@dataclass
class Fetched:
    url: str
    final_url: str
    status: int
    content_type: str
    title: str = ""
    text: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)  # (href, anchor)
    sha256: str = ""
    etag: str = ""
    last_modified: str = ""
    error: str = ""


class Fetcher:
    def __init__(self, delay: float = 0.7, timeout: float = 30.0, respect_robots: bool = True):
        self.delay = delay
        self.timeout = timeout
        self.respect_robots = respect_robots
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "vi,en;q=0.8"})
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._last_request = 0.0

    def _throttle(self) -> None:
        wait = self.delay - (time.time() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.time()

    def allowed_by_robots(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots:
            parser = urllib.robotparser.RobotFileParser()
            parser.set_url(origin + "/robots.txt")
            try:
                self._throttle()
                resp = self.session.get(origin + "/robots.txt", timeout=self.timeout)
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                    self._robots[origin] = parser
                else:
                    self._robots[origin] = None
            except requests.RequestException:
                self._robots[origin] = None
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(USER_AGENT, url)

    def fetch(self, url: str, etag: str = "", last_modified: str = "", referer: str = "") -> Fetched:
        if not self.allowed_by_robots(url):
            return Fetched(url=url, final_url=url, status=0, content_type="",
                           error="blocked_by_robots")
        headers = {}
        if referer:
            headers["Referer"] = referer
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        last_error = ""
        for attempt in range(3):
            try:
                self._throttle()
                resp = self.session.get(url, timeout=self.timeout, headers=headers,
                                        stream=True, allow_redirects=True)
                if resp.status_code == 304:
                    return Fetched(url=url, final_url=resp.url, status=304,
                                   content_type=resp.headers.get("Content-Type", ""),
                                   etag=resp.headers.get("ETag", etag),
                                   last_modified=resp.headers.get("Last-Modified", last_modified))
                if resp.status_code in {429, 503} and attempt < 2:
                    time.sleep(5 * (attempt + 1))
                    continue
                content = b""
                for chunk in resp.iter_content(chunk_size=1 << 16):
                    content += chunk
                    if len(content) > MAX_BYTES:
                        return Fetched(url=url, final_url=resp.url, status=resp.status_code,
                                       content_type=resp.headers.get("Content-Type", ""),
                                       error="too_large")
                return self._parse(url, resp, content)
            except requests.RequestException as exc:  # network, TLS, timeout
                last_error = f"{type(exc).__name__}: {exc}"[:300]
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
        return Fetched(url=url, final_url=url, status=0, content_type="", error=last_error)

    def _parse(self, url: str, resp: requests.Response, content: bytes) -> Fetched:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        sha = hashlib.sha256(content).hexdigest()
        base = dict(url=url, final_url=resp.url, status=resp.status_code,
                    content_type=ctype, sha256=sha,
                    etag=resp.headers.get("ETag", ""),
                    last_modified=resp.headers.get("Last-Modified", ""))
        if resp.status_code >= 400:
            return Fetched(**base, error=f"http_{resp.status_code}")
        if "pdf" in ctype or resp.url.lower().split("?")[0].endswith(".pdf"):
            text, title = pdf_text(content)
            return Fetched(**base, title=title, text=text)
        if "html" in ctype or "xml" in ctype or not ctype:
            return self._parse_html(base, resp, content)
        if "json" in ctype:
            text = content.decode(resp.encoding or "utf-8", errors="replace")
            return Fetched(**base, text=text, links=extract_urls_from_text(text))
        return Fetched(**base, error=f"unsupported_content_type:{ctype[:60]}")

    def _parse_html(self, base: dict, resp: requests.Response, content: bytes) -> Fetched:
        import warnings
        from bs4 import XMLParsedAsHTMLWarning
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
            soup = BeautifulSoup(content, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        if not title:
            h1 = soup.find("h1")
            title = h1.get_text(" ", strip=True) if h1 else ""
        links: list[tuple[str, str]] = []
        base_tag = soup.find("base", href=True)
        link_base = base_tag["href"] if base_tag else ""
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if link_base and not href.startswith(("http://", "https://", "#")):
                from urllib.parse import urljoin as _join
                href = _join(link_base, href)
            links.append((href, a.get_text(" ", strip=True)[:200]))
        # JS-rendered sites often embed data/URLs in JSON script blocks.
        embedded = "\n".join(
            s.get_text() for s in soup.find_all("script")
            if s.get("type") in {"application/json", "application/ld+json"}
            or s.get("id") == "__NEXT_DATA__"
        )
        links.extend(extract_urls_from_text(embedded))
        # Angular/React shells hide document URLs in inline scripts/config.
        inline = "\n".join(s.get_text() for s in soup.find_all("script") if not s.get("src"))
        links.extend(extract_urls_from_text(inline))
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        text = soup.get_text("\n")
        text = re.sub(r"\n{3,}", "\n\n", text)
        if embedded:
            # Keep embedded JSON text searchable for labels/values.
            text = text + "\n" + re.sub(r"<[^>]+>", " ", embedded)[:200_000]
        return Fetched(**base, title=title, text=text, links=links)


_URL_RE = re.compile(r"https?://[^\s\"'<>\\]+|/[A-Za-z0-9_\-./%?=&#]+")


def extract_urls_from_text(text: str) -> list[tuple[str, str]]:
    out = []
    for match in _URL_RE.findall(text or ""):
        url = match.rstrip(".,);]")
        if any(k in url.lower() for k in ("an-toan-von", "bao-cao-thuong-nien",
                                          "lai-suat", "quan-tri-rui-ro", ".pdf",
                                          "content-file", "annual-report", "cbtt")):
            out.append((url, ""))
    return out[:500]


def pdf_text(content: bytes, max_pages: int = 400) -> tuple[str, str]:
    try:
        import pymupdf  # much faster on 300-page annual reports
        doc = pymupdf.open(stream=content, filetype="pdf")
        title = (doc.metadata or {}).get("title") or ""
        pages = [page.get_text() for page in doc[:max_pages]]
        return "\n".join(pages), title
    except Exception:
        pass
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", ""
    try:
        reader = PdfReader(io.BytesIO(content))
        title = ""
        if reader.metadata and reader.metadata.title:
            title = str(reader.metadata.title)
        pages = []
        for page in reader.pages[:max_pages]:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                pages.append("")
        return "\n".join(pages), title
    except Exception:
        return "", ""
