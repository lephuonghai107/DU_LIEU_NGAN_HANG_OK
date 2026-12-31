"""Extract CAR and average interest-rate observations from disclosure text.

Rules that protect the dataset:
- A value is only recorded when its metric label and a percentage appear in
  the same sentence (or a tight window around the label). Bare percentages
  elsewhere in a document are never guessed into a metric.
- Regulatory minima ("tối thiểu 8%") are flagged, not stored as a bank's CAR.
- Every observation carries the evidence sentence and source URL so a human
  can audit it in one click. Nothing is interpolated or derived silently;
  the one allowed derivation (deposit = lending - spread) is labelled.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field

from .normalize import extract_period, norm, parse_percent

METRICS = {
    "car": {
        "label_vi": "Tỷ lệ an toàn vốn (CAR)",
        "patterns": [
            r"ty le an toan von(?: toi thieu)?(?: \(car\))?",
            r"\bcar\b",
            r"capital adequacy ratio",
            r"he so an toan von",
        ],
        "range": (5.0, 35.0),
    },
    "car_tier1": {
        "label_vi": "Tỷ lệ an toàn vốn cấp 1",
        "patterns": [
            r"ty le an toan von cap 1",
            r"ty le von cap 1",
            r"cet1 ratio",
            r"tier 1 capital ratio",
        ],
        "range": (4.0, 35.0),
    },
    "avg_lending_rate": {
        "label_vi": "Lãi suất cho vay bình quân",
        "patterns": [
            r"lai suat cho vay(?: khcn| khdn| khach hang ca nhan| khach hang doanh nghiep)? binh quan",
            r"lai suat cho vay binh quan",
            r"average lending interest rate",
            r"average lending rate",
        ],
        "range": (2.0, 25.0),
    },
    "avg_deposit_rate": {
        "label_vi": "Lãi suất huy động/tiền gửi bình quân",
        "patterns": [
            r"lai suat huy dong binh quan",
            r"lai suat tien gui binh quan",
            r"lai suat huy dong von binh quan",
            r"average deposit interest rate",
            r"average deposit rate",
            r"average mobilization interest rate",
        ],
        "range": (0.1, 15.0),
    },
    "rate_spread": {
        "label_vi": "Chênh lệch lãi suất cho vay và huy động bình quân",
        "patterns": [
            r"chenh lech lai suat (?:tien gui va cho vay|cho vay va huy dong|cho vay va tien gui|huy dong va cho vay) binh quan",
            r"chenh lech lai suat binh quan",
            r"interest rate spread",
            r"spread between (?:average )?(?:deposit and lending|lending and deposit)",
        ],
        "range": (0.0, 10.0),
    },
}

_PCT_RE = re.compile(r"(\d{1,3}(?:[.,]\d{1,3})?)\s*%")
_SENTENCE_SPLIT = re.compile(r"(?<=[.;\n])\s+|\s{2,}")


@dataclass
class Observation:
    ticker: str
    metric: str
    value_pct: float
    period: str = ""
    period_end: str = ""
    scope: str = ""          # hop_nhat | rieng_le | ""
    segment: str = ""        # khcn | khdn | toan_hang | ""
    source_url: str = ""
    source_title: str = ""
    source_type: str = ""    # html | pdf | annual_report
    published_date: str = ""
    evidence: str = ""
    confidence: str = "medium"  # high | medium | low
    derived: str = ""        # "" or derivation note
    retrieved_at: str = ""
    obs_id: str = field(default="")

    def finalize(self) -> "Observation":
        key = "|".join([
            self.ticker, self.metric, self.period_end or self.period,
            self.scope, self.segment, f"{self.value_pct:.4f}", self.source_url,
        ])
        self.obs_id = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        return self

    def to_dict(self) -> dict:
        return asdict(self)


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text or "")
    parts = _SENTENCE_SPLIT.split(text)
    return [p.strip() for p in parts if len(p.strip()) >= 12]


def _scope_segment(sentence_norm: str) -> tuple[str, str]:
    scope = ""
    if "hop nhat" in sentence_norm:
        scope = "hop_nhat"
    elif "rieng le" in sentence_norm:
        scope = "rieng_le"
    segment = ""
    if "khcn" in sentence_norm or "khach hang ca nhan" in sentence_norm:
        segment = "khcn"
    elif "khdn" in sentence_norm or "khach hang doanh nghiep" in sentence_norm:
        segment = "khdn"
    elif "toan hang" in sentence_norm:
        segment = "toan_hang"
    return scope, segment


def extract_observations(
    *, ticker: str, text: str, title: str, source_url: str,
    source_type: str = "html", published_date: str = "", retrieved_at: str = "",
) -> list[Observation]:
    title_period, title_period_end = extract_period(title)
    observations: list[Observation] = []
    seen: set[tuple] = set()

    # Table rows first (CAR disclosure PDFs): a row such as
    # "Tỷ lệ an toàn vốn (CAR) 12.02% 12.06%" under RIÊNG LẺ | HỢP NHẤT
    # columns yields two scoped observations, not one ambiguous value.
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    table_values: set[tuple[str, float]] = set()
    for idx, line in enumerate(lines):
        ln = norm(line)
        for metric in ("car", "car_tier1"):
            if not any(re.search(pat, ln) for pat in METRICS[metric]["patterns"]):
                continue
            if metric == "car" and ("cap 1" in ln or "cet1" in ln):
                continue
            pcts = _PCT_RE.findall(ln)
            if not pcts or any(w in ln.split(pcts[0])[0][-40:]
                               for w in ("toi thieu", "minimum", "tren ", "yeu cau", "hon ", "khoang ")):
                continue
            header = norm(" ".join(lines[max(0, idx - 40):idx]))
            scopes: list[str] = []
            if len(pcts) >= 2 and "rieng le" in header and "hop nhat" in header:
                scopes = (["rieng_le", "hop_nhat"]
                          if header.rfind("rieng le") < header.rfind("hop nhat")
                          else ["hop_nhat", "rieng_le"])
            elif "hop nhat" in ln:
                scopes = ["hop_nhat"]
            elif "rieng le" in ln:
                scopes = ["rieng_le"]
            period, period_end = extract_period(line)
            if not period:
                period, period_end = title_period, title_period_end
            if not period:
                period, period_end = extract_period(" ".join(lines[:60]))
            for pos, raw in enumerate(pcts[:2] if scopes else pcts[:1]):
                value = parse_percent(raw)
                if value is None or not (5.0 <= value <= 35.0):
                    continue
                scope = scopes[pos] if pos < len(scopes) else ""
                key = (metric, value, period_end, scope, "")
                if key in seen:
                    continue
                seen.add(key)
                table_values.add((metric, value))
                observations.append(Observation(
                    ticker=ticker, metric=metric, value_pct=value,
                    period=period, period_end=period_end, scope=scope,
                    source_url=source_url, source_title=title,
                    source_type=source_type, published_date=published_date,
                    evidence=line[:500],
                    confidence="high" if scope and period else "medium",
                    retrieved_at=retrieved_at,
                ).finalize())

    # Column-major CAR table (e.g. SHB disclosure PDF): labels
    # "Tỷ lệ vốn cấp 1 (=A1/B)" / "Tỷ lệ an toàn vốn (=A/B)" appear first,
    # then each scope column's numbers, ending with tier1% and CAR% pairs
    # under a Riêng lẻ | Hợp nhất header.
    for idx in range(len(lines) - 1):
        if ("ty le von cap 1" in norm(lines[idx])
                and "ty le an toan von" in norm(lines[idx + 1])):
            header = norm(" ".join(lines[max(0, idx - 40):idx]))
            if "rieng le" not in header or "hop nhat" not in header:
                continue
            pct_lines = []
            for follow in lines[idx + 2:idx + 47]:
                m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{1,3})?)\s*%", follow)
                if m:
                    pct_lines.append(parse_percent(m.group(1)))
            if len(pct_lines) < 4:
                continue
            period, period_end = title_period, title_period_end
            if not period:
                period, period_end = extract_period(" ".join(lines[:60]))
            scopes = (["rieng_le", "hop_nhat"]
                      if header.rfind("rieng le") < header.rfind("hop nhat")
                      else ["hop_nhat", "rieng_le"])
            for block_no, scope in enumerate(scopes):
                tier1, car = pct_lines[block_no * 2], pct_lines[block_no * 2 + 1]
                for metric, value in (("car_tier1", tier1), ("car", car)):
                    if value is None or not (4.0 <= value <= 35.0):
                        continue
                    key = (metric, value, period_end, scope, "")
                    if key in seen:
                        continue
                    seen.add(key)
                    table_values.add((metric, value))
                    observations.append(Observation(
                        ticker=ticker, metric=metric, value_pct=value,
                        period=period, period_end=period_end, scope=scope,
                        source_url=source_url, source_title=title,
                        source_type=source_type,
                        published_date=published_date,
                        evidence=(f"{lines[idx]} / {lines[idx + 1]}: "
                                  f"{tier1}% / {car}% ({scope})"),
                        confidence="high" if period else "medium",
                        retrieved_at=retrieved_at,
                    ).finalize())
            break

    # Units are single lines, adjacent-line joins (wrapped sentences) and
    # sentences inside long lines. A label and its value must share a unit:
    # navigation/footer text between them can no longer create false values.
    units: list[str] = []
    for i, line in enumerate(lines):
        if len(line) >= 12:
            units.append(line)
        if i + 1 < len(lines):
            joined = line + " " + lines[i + 1]
            if len(joined) <= 400:
                units.append(joined)
        if len(line) > 300:
            units.extend(_sentences(line))
    for sentence in units:
        if sentence.lstrip().startswith("{") or '"@context"' in sentence:
            continue
        sn = norm(sentence)
        for metric, spec in METRICS.items():
            # Every label occurrence: page titles/breadcrumbs repeat the
            # label before the sentence that actually carries the value.
            label_matches = []
            for pattern in spec["patterns"]:
                label_matches.extend(re.finditer(pattern, sn))
            for label_match in sorted(label_matches, key=lambda m: m.start()):
                tail = sn[label_match.end(): label_match.end() + 160]
                pcts = _PCT_RE.findall(tail)
                if not pcts:
                    continue
                if metric == "car" and ("cap 1" in tail[:30] or "cet1" in tail[:30]):
                    continue
                value = parse_percent(pcts[0])
                if value is None or (metric, value) in table_values:
                    continue
                lo, hi = spec["range"]
                if not (lo <= value <= hi):
                    continue
                value_pos = label_match.end() + tail.find(pcts[0])
                is_minimum = ("toi thieu" in sn[max(0, label_match.start() - 40):value_pos]
                              or "minimum" in sn[max(0, label_match.start() - 40):value_pos])
                if metric in {"car", "car_tier1"} and is_minimum:
                    continue
                before_value = sn[max(0, value_pos - 30):value_pos]
                if any(w in before_value for w in ("tren ", "toi thieu", "yeu cau", "dat muc", "hon ", "khoang ", "xap xi", "gan ", "duoi ", "it nhat", "nguong ")):
                    continue  # "duy trì trên 12%", "mức 8% NHNN yêu cầu": not a disclosed value
                # Scope/segment from the local window, not the whole page chunk.
                window = sn[max(0, label_match.start() - 120):value_pos + 40]
                scope, segment = _scope_segment(window)
                period, period_end = extract_period(
                    sentence[max(0, label_match.start() - 80):value_pos + 60])
                if not period or (len(period) == 4 and title_period_end):
                    period, period_end = title_period, title_period_end
                confidence = "high" if period else "medium"
                if len(pcts) > 1 and metric != "rate_spread":
                    confidence = "low"
                key = (metric, value, period_end, scope, segment)
                if key in seen:
                    continue
                seen.add(key)
                table_values.add((metric, value))
                observations.append(Observation(
                    ticker=ticker, metric=metric, value_pct=value,
                    period=period, period_end=period_end, scope=scope,
                    segment=segment, source_url=source_url, source_title=title,
                    source_type=source_type, published_date=published_date,
                    evidence=sentence[max(0, label_match.start() - 80):
                                  label_match.start() + 320].strip(),
                    confidence=confidence,
                    retrieved_at=retrieved_at,
                ).finalize())
    return observations


def derive_deposit_from_spread(observations: list[Observation]) -> list[Observation]:
    """Deposit = lending - spread, only when both share period+segment and
    no directly disclosed deposit rate exists. Always labelled derived."""
    out: list[Observation] = []
    by_key: dict[tuple, dict[str, Observation]] = {}
    for obs in observations:
        by_key.setdefault((obs.ticker, obs.period_end, obs.segment), {})[obs.metric] = obs
    for (ticker, period_end, segment), group in by_key.items():
        if "avg_deposit_rate" in group:
            continue
        lending = group.get("avg_lending_rate")
        spread = group.get("rate_spread")
        if not lending or not spread or not period_end:
            continue
        value = round(lending.value_pct - spread.value_pct, 4)
        if not (0.1 <= value <= 15.0):
            continue
        out.append(Observation(
            ticker=ticker, metric="avg_deposit_rate", value_pct=value,
            period=lending.period, period_end=period_end, segment=segment,
            source_url=spread.source_url, source_title=spread.source_title,
            source_type=spread.source_type,
            evidence=(f"Derived: lending {lending.value_pct}% - spread "
                      f"{spread.value_pct}% (sources in observations table)"),
            confidence="low", derived="lending_minus_spread",
            retrieved_at=spread.retrieved_at,
        ).finalize())
    return out
