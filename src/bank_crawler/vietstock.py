"""Vietstock CAR-report mirror (user-directed source, 2026-12-31).

Pattern supplied by the user: replace the ticker in
https://finance.vietstock.vn/VPB/tai-tai-lieu.htm?doctype=31
doctype=31 is "Báo cáo tỷ lệ an toàn vốn". The listing page loads its
documents from POST /data/getdocument {code, page, type=31}; each item
carries a direct PDF URL on static2.vietstock.vn. Observations extracted
here are labelled source_type="vietstock_car_report" so they never mix
silently with values taken from the bank's own website.
"""
from __future__ import annotations

import re
import time
from urllib.parse import quote

import requests

from .extract import extract_observations
from .fetch import USER_AGENT, Fetcher
from .normalize import extract_period

LISTING = "https://finance.vietstock.vn/{ticker}/tai-tai-lieu.htm?doctype=31"
API = "https://finance.vietstock.vn/data/getdocument"
DOCTYPE_CAR = 31


def list_car_documents(ticker: str, *, delay: float = 0.7,
                       max_pages: int = 3) -> list[dict]:
    """Return [{title, url}] newest first; empty list on any failure."""
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT,
                            "Accept-Language": "vi,en;q=0.8",
                            "Referer": LISTING.format(ticker=ticker)})
    try:
        page = session.get(LISTING.format(ticker=ticker), timeout=30)
        if page.status_code != 200:
            return []
        match = (re.search(r'_tokenString\s*=\s*["\']([^"\']+)', page.text)
                 or re.search(r'name=__RequestVerificationToken type=hidden '
                              r'value=([A-Za-z0-9_-]+)', page.text))
        if not match:
            return []
        token = match.group(1)
        documents: list[dict] = []
        total = None
        for page_no in range(1, max_pages + 1):
            time.sleep(delay)
            resp = session.post(API, timeout=30, data={
                "code": ticker, "page": page_no, "type": DOCTYPE_CAR,
                "__RequestVerificationToken": token})
            if resp.status_code != 200:
                break
            items = resp.json()
            if not items:
                break
            total = items[0].get("TotalRow", total)
            for item in items:
                url = (item.get("Url") or "").strip()
                if url:
                    documents.append({
                        "title": (item.get("Title") or "").strip(),
                        "url": quote(url, safe=":/?&=%.-_~"),
                    })
            if total is not None and len(documents) >= total:
                break
        return documents
    except (requests.RequestException, ValueError):
        return []


def crawl_vietstock_car(bank: dict, fetcher: Fetcher, *, since_year: int,
                        existing_docs: dict[str, dict], refresh: bool,
                        now: str, max_pdfs: int = 12,
                        delay: float = 0.7) -> tuple[list[dict], list[dict]]:
    ticker = bank["ticker"]
    observations: list[dict] = []
    documents: list[dict] = []
    fetched_pdfs = 0
    for item in list_car_documents(ticker, delay=delay):
        if fetched_pdfs >= max_pdfs:
            break
        period, period_end = extract_period(item["title"])
        year = int(period_end[:4]) if period_end else 0
        if year and year < since_year:
            continue
        url = item["url"]
        old = existing_docs.get(url, {})
        fetched = fetcher.fetch(
            url, etag="" if refresh else old.get("etag", ""),
            last_modified="" if refresh else old.get("last_modified", ""),
            referer=LISTING.format(ticker=ticker))
        fetched_pdfs += 1
        if fetched.status == 304:
            documents.append({**old, "url": url, "last_checked": now})
            continue
        documents.append({
            "ticker": ticker, "doc_type": "car_disclosure",
            "title": item["title"][:300], "url": url,
            "final_url": fetched.final_url, "status": fetched.status,
            "content_type": fetched.content_type[:80],
            "sha256": fetched.sha256, "etag": fetched.etag,
            "last_modified": fetched.last_modified,
            "first_seen": old.get("first_seen") or now, "last_checked": now,
            "error": fetched.error,
        })
        if fetched.error or fetched.status >= 400 or not fetched.text:
            continue
        found = extract_observations(
            ticker=ticker, text=fetched.text, title=item["title"],
            source_url=url, source_type="vietstock_car_report",
            retrieved_at=now)
        observations.extend(
            o.to_dict() for o in found
            if not o.period_end or int(o.period_end[:4]) >= since_year)
    return observations, documents
