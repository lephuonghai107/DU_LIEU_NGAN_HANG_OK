"""URL discovery: seed pages + sitemap + scored same-domain BFS.

Only official bank domains (and their subdomains / CDN hosts listed in
config) are crawled. Links are scored by Vietnamese disclosure keywords in
the URL slug and anchor text; the crawler follows the highest scores first
so a small page budget still reaches CAR / annual-report / rate pages.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from .normalize import norm

KEYWORD_SCORES = {
    "ty-le-an-toan-von": 100, "an-toan-von": 90, "car": 60,
    "quan-tri-rui-ro": 70, "risk-management": 60, "basel": 70,
    "bao-cao-thuong-nien": 100, "annual-report": 90,
    "lai-suat-cho-vay-binh-quan": 100, "chenh-lech-lai-suat": 100,
    "cong-bo-lai-suat": 80, "lai-suat-binh-quan": 90,
    "nha-dau-tu": 40, "thong-tu-41": 80, "thong-tu-14": 80, "pillar": 70, "cbtt": 45, "quan-he-co-dong": 40, "investor": 40,
    "cong-bo-thong-tin": 35, "bao-cao-tai-chinh": 30,
    "ty le an toan von": 100, "bao cao thuong nien": 100,
    "lai suat cho vay binh quan": 100, "chenh lech lai suat": 100,
    "lai suat huy dong binh quan": 100, "quan tri rui ro": 70,
    "nha dau tu": 40, "cong bo thong tin": 35,
}

SKIP_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".svg", ".css", ".js",
                   ".ico", ".zip", ".rar", ".mp4", ".mp3", ".woff", ".woff2")
DOC_EXTENSIONS = (".pdf", ".xlsx", ".xls", ".docx", ".doc")


def registrable_domain(host: str) -> str:
    host = (host or "").lower().strip(".")
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in {"com", "net", "org", "edu"} and parts[-1] == "vn":
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def same_bank_host(url: str, allowed_domains: list[str]) -> bool:
    host = urlparse(url).hostname or ""
    return any(
        host == d or host.endswith("." + d) or registrable_domain(host) == registrable_domain(d)
        for d in allowed_domains
    )


def score_link(url: str, anchor_text: str = "") -> int:
    slug = norm(urlparse(url).path.replace("-", " ").replace("_", " ").replace("/", " "))
    slug_dash = urlparse(url).path.lower()
    anchor = norm(anchor_text)
    score = 0
    for keyword, points in KEYWORD_SCORES.items():
        if keyword in slug_dash or keyword in slug or keyword in anchor:
            score = max(score, points)
    if urlparse(url).path.lower().endswith(".pdf"):
        score += 40  # disclosure PDFs carry the actual values; fetch early
    year_m = re.search(r"(20\d{2})", slug_dash)
    if year_m and score >= 80:
        score += max(0, int(year_m.group(1)) - 2020)  # newest disclosures first
    if "phat-trien-ben-vung" in slug_dash or "sustainability" in slug_dash:
        score = min(score, 15)  # ESG report, not the annual report/CAR source
    # Pagination of a relevant listing page stays relevant.
    if re.search(r"(page|trang|p)=\d+", url.lower()):
        score = max(score, 30)
    return score


def clean_url(base: str, href: str) -> str | None:
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
        return None
    url = urljoin(base, href.strip())
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return None
    if parsed.path.lower().endswith(SKIP_EXTENSIONS):
        return None
    # Drop tracking params, keep pagination/filter params.
    keep = []
    for pair in parsed.query.split("&"):
        if pair and not pair.lower().startswith(("utm_", "fbclid", "gclid")):
            keep.append(pair)
    query = "&".join(keep)
    path = parsed.path
    # Some bank menus emit relative links that duplicate a segment
    # (/nha-dau-tu/nha-dau-tu/...); collapse consecutive repeats.
    segments = [seg for seg in path.split("/") if seg]
    deduped = [seg for i, seg in enumerate(segments)
               if i == 0 or seg != segments[i - 1]]
    path = "/" + "/".join(deduped)
    if parsed.path.endswith("/") and not path.endswith("/"):
        path += "/"
    return parsed._replace(fragment="", query=query, path=path).geturl()


def classify_document(url: str, title: str = "") -> str:
    """annual_report | car_disclosure | rate_disclosure | other"""
    hay = norm(urlparse(url).path.replace("-", " ").replace("_", " ")) + " " + norm(title)
    if "phat trien ben vung" in norm(title):
        return "other"
    if "bao cao thuong nien" in hay or "annual report" in hay or "bctn" in hay:
        return "annual_report"
    if "an toan von" in hay or re.search(r"\bcar\b", hay) or "basel" in hay:
        return "car_disclosure"
    if ("lai suat cho vay binh quan" in hay or "chenh lech lai suat" in hay
            or "cong bo lai suat" in hay or "lai suat huy dong binh quan" in hay):
        return "rate_disclosure"
    return "other"
