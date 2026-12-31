"""CSV/JSON/Excel outputs. Existing rows are reused, never re-derived.

Reuse-first rule: a document already in data/documents.csv with the same
URL is revalidated with ETag/Last-Modified; unchanged documents are not
downloaded or re-extracted again. Observations merge by obs_id.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

OBS_FIELDS = ["obs_id", "ticker", "metric", "value_pct", "period", "period_end",
              "scope", "segment", "confidence", "derived", "source_type",
              "source_title", "source_url", "published_date", "evidence",
              "retrieved_at"]
DOC_FIELDS = ["ticker", "doc_type", "title", "url", "final_url", "status",
              "content_type", "sha256", "etag", "last_modified",
              "first_seen", "last_checked", "error"]


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def merge_observations(existing: list[dict], new: list[dict]) -> list[dict]:
    by_id = {row["obs_id"]: row for row in existing if row.get("obs_id")}
    for row in new:
        by_id[row["obs_id"]] = row
    rows = list(by_id.values())
    rows.sort(key=lambda r: (r["ticker"], r["metric"], r["period_end"], r["segment"]))
    return rows


def merge_documents(existing: list[dict], new: list[dict]) -> list[dict]:
    by_url = {row["url"]: row for row in existing if row.get("url")}
    for row in new:
        old = by_url.get(row["url"], {})
        row = {**old, **{k: v for k, v in row.items() if v not in ("", None)}}
        row["first_seen"] = old.get("first_seen") or row.get("first_seen", "")
        by_url[row["url"]] = row
    rows = list(by_url.values())
    rows.sort(key=lambda r: (r["ticker"], r["doc_type"], r["url"]))
    return rows


def latest_by_bank(observations: list[dict], tickers: list[str]) -> list[dict]:
    metrics = ["car", "avg_lending_rate", "avg_deposit_rate", "rate_spread"]
    out = []
    for ticker in tickers:
        row: dict = {"ticker": ticker}
        for metric in metrics:
            cands = [o for o in observations
                     if o["ticker"] == ticker and o["metric"] == metric
                     and o["period_end"] and o["confidence"] != "low"]
            # Newest period first; within it prefer exact-date periods,
            # high confidence, direct disclosure, consolidated scope.
            conf = {"high": 2, "medium": 1, "low": 0}
            cands.sort(key=lambda o: (o["period_end"],
                                      0 if len(o["period"]) == 4 else 1,
                                      conf.get(o["confidence"], 0),
                                      0 if o["derived"] else 1,
                                      1 if o["scope"] == "hop_nhat" else 0))
            best = cands[-1] if cands else None
            row[f"{metric}_pct"] = best["value_pct"] if best else ""
            row[f"{metric}_period"] = best["period"] if best else ""
            row[f"{metric}_source"] = best["source_url"] if best else ""
        out.append(row)
    return out


def coverage_rows(observations: list[dict], documents: list[dict],
                  tickers: list[str]) -> list[dict]:
    rows = []
    for ticker in tickers:
        obs = [o for o in observations if o["ticker"] == ticker]
        docs = [d for d in documents if d["ticker"] == ticker]
        row = {"ticker": ticker}
        for metric in ["car", "avg_lending_rate", "avg_deposit_rate", "rate_spread"]:
            periods = sorted({o["period_end"] for o in obs
                              if o["metric"] == metric and o["period_end"]})
            row[f"{metric}_n"] = sum(1 for o in obs if o["metric"] == metric)
            row[f"{metric}_latest"] = periods[-1] if periods else ""
        row["annual_reports"] = sum(1 for d in docs if d["doc_type"] == "annual_report"
                                    and str(d["status"]).startswith("2"))
        row["documents_ok"] = sum(1 for d in docs if str(d["status"]).startswith("2"))
        row["documents_error"] = sum(1 for d in docs if d.get("error"))
        rows.append(row)
    return rows


def write_outputs(data_dir: Path, observations: list[dict],
                  documents: list[dict], tickers: list[str]) -> None:
    write_csv(data_dir / "observations.csv", observations, OBS_FIELDS)
    write_csv(data_dir / "documents.csv", documents, DOC_FIELDS)
    latest = latest_by_bank(observations, tickers)
    latest_fields = list(latest[0].keys()) if latest else ["ticker"]
    write_csv(data_dir / "latest_by_bank.csv", latest, latest_fields)
    coverage = coverage_rows(observations, documents, tickers)
    cov_fields = list(coverage[0].keys()) if coverage else ["ticker"]
    write_csv(data_dir / "coverage_by_bank.csv", coverage, cov_fields)
    (data_dir / "latest_by_bank.json").write_text(
        json.dumps(latest, ensure_ascii=False, indent=2), encoding="utf-8")
    write_excel(data_dir / "du_lieu_ngan_hang.xlsx", observations, documents,
                latest, coverage)


_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean(value):
    return _ILLEGAL.sub("", value) if isinstance(value, str) else value


def write_excel(path: Path, observations, documents, latest, coverage) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
    except ImportError:
        return
    wb = Workbook()
    sheets = [("Latest_by_bank", latest), ("Observations", observations),
              ("Documents", documents), ("Coverage", coverage)]
    for idx, (name, rows) in enumerate(sheets):
        ws = wb.active if idx == 0 else wb.create_sheet()
        ws.title = name
        if not rows:
            continue
        fields = list(rows[0].keys())
        ws.append(fields)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([_clean(row.get(f, "")) for f in fields])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for col, field_name in enumerate(fields, start=1):
            width = min(60, max(12, len(field_name) + 2))
            if field_name in {"evidence", "source_url", "url", "title", "source_title"}:
                width = 55
            ws.column_dimensions[get_column_letter(col)].width = width
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
