from __future__ import annotations

import re
import unicodedata
from datetime import date


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def norm(text: str) -> str:
    """Lower-case, accent-free text for keyword matching (evidence keeps original)."""
    text = strip_accents(text or "").lower()
    text = re.sub(r"[^a-z0-9%.,/:\- ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_percent(raw: str) -> float | None:
    raw = raw.strip().replace(" ", "")
    # Vietnamese decimal comma; a dot before comma is a thousands separator.
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


_DATE_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])[/.\-](0?[1-9]|1[0-2])[/.\-](20\d{2})\b")
_MONTH_RE = re.compile(r"\bthang\s*(0?[1-9]|1[0-2])\s*(?:/|nam\s*)?(20\d{2})\b")
_MONTH_SLASH_RE = re.compile(r"\b(0?[1-9]|1[0-2])/(20\d{2})\b")
_QUARTER_RE = re.compile(r"\bquy\s*(i{1,3}|iv|[1-4])\s*(?:/|nam\s*)?(20\d{2})\b")
_YEAR_RE = re.compile(r"\b(20\d{2})\b")


def extract_period(text: str) -> tuple[str, str]:
    """Return (period_label, period_end_iso). Empty strings when unknown.

    Priority: full date > month/year > quarter/year > bare year. The search
    text should be title + nearby context, never the whole document, so a
    publication date does not masquerade as the reporting period.
    """
    n = norm(text)
    n = re.sub(r"thong tu (?:so )?\d+/(20\d{2})[^ ]*", "thong tu", n)
    m = re.search(r"\b(20\d{2})[/.\-](0?[1-9]|1[0-2])[/.\-](0?[1-9]|[12]\d|3[01])\b", n)
    if m:  # ISO-like filename dates: CAR_2026.06.30.pdf
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return f"{d:02d}/{mo:02d}/{y}", date(y, mo, d).isoformat()
        except ValueError:
            pass
    m = re.search(r"\bt(0?[1-9]|1[0-2])[./\-](20\d{2})\b", n) or re.search(
        r"\b(0[1-9]|1[0-2])(20\d{2})\b", n)
    if m:
        mo, y = int(m.group(1)), int(m.group(2))
        last = [31, 29 if y % 4 == 0 and (y % 100 != 0 or y % 400 == 0) else 28,
                31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo - 1]
        return f"{mo:02d}/{y}", date(y, mo, last).isoformat()
    m = re.search(r"\b(0?[1-9]|[12]\d|3[01])\s+thang\s+(0?[1-9]|1[0-2])\s+(?:nam\s+)?(20\d{2})\b", n)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return f"{d:02d}/{mo:02d}/{y}", date(y, mo, d).isoformat()
        except ValueError:
            pass
    m = _DATE_RE.search(n)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return f"{d:02d}/{mo:02d}/{y}", date(y, mo, d).isoformat()
        except ValueError:
            pass
    m = re.search(r"\b6 thang dau nam (20\d{2})\b", n)
    if m:
        y = int(m.group(1))
        return f"30/06/{y}", date(y, 6, 30).isoformat()
    m = _MONTH_RE.search(n) or _MONTH_SLASH_RE.search(n)
    if m:
        mo, y = int(m.group(1)), int(m.group(2))
        last = [31, 29 if y % 4 == 0 and (y % 100 != 0 or y % 400 == 0) else 28,
                31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo - 1]
        return f"{mo:02d}/{y}", date(y, mo, last).isoformat()
    m = _QUARTER_RE.search(n)
    if m:
        q_raw, y = m.group(1), int(m.group(2))
        q = {"i": 1, "ii": 2, "iii": 3, "iv": 4}.get(q_raw, None)
        if q is None:
            q = int(q_raw)
        month = q * 3
        last = [31, 30, 30, 31][q - 1]
        return f"Q{q}/{y}", date(y, month, last).isoformat()
    m = _YEAR_RE.search(n)
    if m:
        y = int(m.group(1))
        return str(y), date(y, 12, 31).isoformat()
    return "", ""
