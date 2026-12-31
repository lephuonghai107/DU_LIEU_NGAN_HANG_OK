from __future__ import annotations

import heapq
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree

from .discover import DOC_EXTENSIONS, classify_document, clean_url, same_bank_host, score_link
from .extract import derive_deposit_from_spread, extract_observations
from .fetch import Fetcher
from .normalize import extract_period, norm
from .store import (merge_documents, merge_observations, read_csv, write_outputs)
from .vietstock import crawl_vietstock_car

ROOT = Path(__file__).resolve().parents[2]


def load_banks(config_path: Path | None = None) -> list[dict]:
    path = config_path or ROOT / "config" / "banks.json"
    return json.loads(path.read_text(encoding="utf-8"))["banks"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sitemap_urls(fetcher: Fetcher, bank: dict, limit: int = 3000) -> list[str]:
    urls: list[str] = []
    for domain in bank["domains"]:
        for path in ("/sitemap.xml", "/sitemap_index.xml"):
            fetched = fetcher.fetch(f"https://{domain}{path}")
            if fetched.status != 200 or not fetched.text:
                continue
            found = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", fetched.text)
            # One level of sitemap index expansion.
            for loc in found[:20]:
                if loc.endswith(".xml"):
                    sub = fetcher.fetch(loc)
                    if sub.status == 200:
                        urls.extend(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sub.text))
                else:
                    urls.append(loc)
            if urls:
                break
        if urls:
            break
    scored = [(score_link(u), u) for u in set(urls)]
    scored = [(s, u) for s, u in scored if s >= 35]
    scored.sort(reverse=True)
    return [u for _, u in scored[:limit]]


def crawl_bank(bank: dict, fetcher: Fetcher, *, max_pages: int = 120,
               max_depth: int = 3, since_year: int = 2020,
               existing_docs: dict[str, dict] | None = None,
               refresh: bool = False) -> tuple[list[dict], list[dict], dict]:
    existing_docs = existing_docs or {}
    ticker = bank["ticker"]
    domains = bank["domains"]
    seeds: list[str] = []
    for group in ("car", "annual_report", "rates", "investor"):
        seeds.extend(bank.get("seeds", {}).get(group, []))
    seeds.append(bank["homepage"])
    seeds = list(dict.fromkeys(seeds))

    # Priority queue: (-score, depth, url). Seeds start at top priority.
    queue: list[tuple[int, int, str, str, str]] = []
    queued: set[str] = set()
    for seed in seeds:
        heapq.heappush(queue, (-1000, 0, seed, "", bank["homepage"]))
        queued.add(seed)
    for url in _sitemap_urls(fetcher, bank):
        if url not in queued and same_bank_host(url, domains):
            heapq.heappush(queue, (-score_link(url), 1, url, "", bank["homepage"]))
            queued.add(url)

    visited: set[str] = set()
    annual_pdfs = 0
    observations: list[dict] = []
    documents: list[dict] = []
    stats = {"ticker": ticker, "pages_fetched": 0, "pages_ok": 0,
             "unchanged_304": 0, "errors": 0, "observations": 0}

    while queue and stats["pages_fetched"] < max_pages:
        neg_score, depth, url, hint_title, parent_url = heapq.heappop(queue)
        if url in visited:
            continue
        visited.add(url)
        if (url.lower().split("?")[0].endswith(".pdf")
                and classify_document(url, hint_title) == "annual_report"):
            annual_pdfs += 1
            if annual_pdfs > 3:
                continue  # newest 3 annual reports; CAR PDFs carry the series
        old = existing_docs.get(url, {})
        fetched = fetcher.fetch(
            url,
            etag="" if refresh else old.get("etag", ""),
            last_modified="" if refresh else old.get("last_modified", ""),
            referer=parent_url,
        )
        stats["pages_fetched"] += 1
        if fetched.status == 304:
            stats["unchanged_304"] += 1
            documents.append({**old, "url": url, "last_checked": _now()})
            continue
        effective_title = fetched.title or hint_title
        doc_type = classify_document(fetched.final_url or url, effective_title)
        documents.append({
            "ticker": ticker, "doc_type": doc_type, "title": effective_title[:300],
            "url": url, "final_url": fetched.final_url, "status": fetched.status,
            "content_type": fetched.content_type[:80], "sha256": fetched.sha256,
            "etag": fetched.etag, "last_modified": fetched.last_modified,
            "first_seen": old.get("first_seen") or _now(), "last_checked": _now(),
            "error": fetched.error,
        })
        if fetched.error or fetched.status >= 400:
            stats["errors"] += 1
            continue
        stats["pages_ok"] += 1

        # Extract from every fetched page; label+value rules prevent noise.
        if fetched.text:
            source_type = "annual_report" if doc_type == "annual_report" else (
                "pdf" if "pdf" in fetched.content_type else "html")
            period, _ = extract_period(effective_title)
            year_match = re.search(r"(20\d{2})", period)
            if not (doc_type == "annual_report" and year_match
                    and int(year_match.group(1)) < since_year):
                from urllib.parse import unquote
                found = extract_observations(
                    ticker=ticker, text=fetched.text,
                    title=effective_title + " " + unquote(fetched.final_url or url),
                    source_url=fetched.final_url or url, source_type=source_type,
                    retrieved_at=_now(),
                )
                observations.extend(
                    o.to_dict() for o in found
                    if not o.period_end or int(o.period_end[:4]) >= since_year)

        if depth >= max_depth:
            continue
        for href, anchor in fetched.links:
            child = clean_url(fetched.final_url or url, href)
            if not child or child in visited or child in queued:
                continue
            if not same_bank_host(child, domains):
                continue
            score = score_link(child, anchor)
            child_type = classify_document(child, anchor)
            if urlparse(child).path.lower().endswith(DOC_EXTENSIONS) and child_type != "other":
                score = max(score, 110 if child_type == "annual_report" else 140)
            is_doc = urlparse(child).path.lower().endswith(DOC_EXTENSIONS)
            if score < 30 and not (depth == 0 and url == bank["homepage"] and not is_doc):
                continue
            if is_doc and score < 35:
                continue
            if classify_document(child, anchor) == "annual_report":
                year_m = re.search(r"(20\d{2})", child + " " + anchor)
                if year_m and int(year_m.group(1)) < since_year:
                    continue
            heapq.heappush(queue, (-score, depth + 1, child, (anchor or fetched.title)[:300], fetched.final_url or url))
            queued.add(child)

    # User-directed Vietstock CAR mirror (doctype=31), labelled separately.
    vs_obs, vs_docs = crawl_vietstock_car(
        bank, fetcher, since_year=since_year, existing_docs=existing_docs,
        refresh=refresh, now=_now(), delay=fetcher.delay)
    observations.extend(vs_obs)
    documents.extend(vs_docs)
    stats["pages_fetched"] += len(vs_docs)
    stats["pages_ok"] += sum(1 for d in vs_docs if str(d["status"]).startswith("2"))
    stats["errors"] += sum(1 for d in vs_docs if d.get("error"))
    stats["observations"] = len(observations)
    return observations, documents, stats


def _checkpoint(data_dir, existing_obs, existing_docs, new_obs, new_docs):
    observations = merge_observations(existing_obs, new_obs)
    documents = merge_documents(existing_docs, new_docs)
    write_outputs(data_dir, observations, documents,
                  [b["ticker"] for b in load_banks()])


def run_crawl(*, tickers: list[str] | None = None, max_pages: int = 120,
              since_year: int = 2020, delay: float = 0.7,
              refresh: bool = False, data_dir: Path | None = None,
              respect_robots: bool = True) -> dict:
    banks = load_banks()
    if tickers:
        wanted = {t.upper() for t in tickers}
        banks = [b for b in banks if b["ticker"] in wanted]
    data_dir = data_dir or ROOT / "data"
    existing_obs = read_csv(data_dir / "observations.csv")
    existing_docs = read_csv(data_dir / "documents.csv")
    docs_by_url = {d["url"]: d for d in existing_docs if d.get("url")}

    fetcher = Fetcher(delay=delay, respect_robots=respect_robots)
    all_new_obs: list[dict] = []
    all_new_docs: list[dict] = []
    report = {"started_at": _now(), "banks": []}
    for bank in banks:
        obs, docs, stats = crawl_bank(
            bank, fetcher, max_pages=max_pages, since_year=since_year,
            existing_docs=docs_by_url, refresh=refresh,
        )
        all_new_obs.extend(obs)
        all_new_docs.extend(docs)
        report["banks"].append(stats)
        # Checkpoint after every bank: a timeout mid-run keeps finished banks.
        _checkpoint(data_dir, existing_obs, existing_docs, all_new_obs, all_new_docs)
        print(f"{bank['ticker']}: pages={stats['pages_fetched']} ok={stats['pages_ok']} "
              f"errors={stats['errors']} obs={stats['observations']}", flush=True)

    # Derived deposit rate, clearly labelled, only from same-period pairs.
    from .extract import Observation
    obs_objects = [Observation(**{k: (float(v) if k == "value_pct" else v)
                                  for k, v in o.items() if k in Observation.__dataclass_fields__})
                   for o in all_new_obs]
    derived = [o.to_dict() for o in derive_deposit_from_spread(obs_objects)]
    all_new_obs.extend(derived)

    observations = merge_observations(existing_obs, all_new_obs)
    documents = merge_documents(existing_docs, all_new_docs)
    all_tickers = [b["ticker"] for b in load_banks()]
    write_outputs(data_dir, observations, documents, all_tickers)
    report["finished_at"] = _now()
    report["total_observations"] = len(observations)
    report["total_documents"] = len(documents)
    (data_dir / "run_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
