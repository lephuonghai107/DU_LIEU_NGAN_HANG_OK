from __future__ import annotations

import argparse
import json
from pathlib import Path

from .crawl import ROOT, load_banks, run_crawl
from .store import read_csv


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bank-crawler",
        description="Crawl CAR, báo cáo thường niên, lãi suất cho vay/huy động "
                    "bình quân từ website chính thức của các ngân hàng.")
    sub = parser.add_subparsers(dest="command", required=True)

    crawl = sub.add_parser("crawl", help="Crawl và cập nhật data/")
    crawl.add_argument("--tickers", default="",
                       help="Danh sách mã, cách nhau dấu phẩy. Trống = 28 ngân hàng.")
    crawl.add_argument("--max-pages", type=int, default=120,
                       help="Số trang tối đa mỗi ngân hàng (mặc định 120)")
    crawl.add_argument("--since-year", type=int, default=2020,
                       help="Bỏ qua báo cáo thường niên trước năm này")
    crawl.add_argument("--delay", type=float, default=0.7,
                       help="Giây chờ giữa hai request")
    crawl.add_argument("--refresh", action="store_true",
                       help="Tải lại cả tài liệu đã có (mặc định dùng ETag, không tải lại)")
    crawl.add_argument("--data-dir", default="")

    sub.add_parser("banks", help="Liệt kê 28 ngân hàng và seed URL")
    sub.add_parser("coverage", help="In độ phủ dữ liệu hiện tại")

    args = parser.parse_args(argv)
    if args.command == "banks":
        for bank in load_banks():
            seeds = sum(len(v) for v in bank.get("seeds", {}).values())
            print(f"{bank['ticker']:4} {bank['name']:<45} {bank['homepage']}  seeds={seeds}")
        return 0
    if args.command == "coverage":
        rows = read_csv(ROOT / "data" / "coverage_by_bank.csv")
        if not rows:
            print("Chưa có dữ liệu. Chạy: python -m bank_crawler crawl")
            return 1
        for row in rows:
            print(f"{row['ticker']:4} CAR={row['car_n']:>3} (mới nhất {row['car_latest'] or '-'}) "
                  f"cho vay BQ={row['avg_lending_rate_n']:>3} huy động BQ={row['avg_deposit_rate_n']:>3} "
                  f"chênh lệch={row['rate_spread_n']:>3} BCTN={row['annual_reports']}")
        return 0
    tickers = [t.strip() for t in args.tickers.split(",") if t.strip()] or None
    report = run_crawl(
        tickers=tickers, max_pages=args.max_pages, since_year=args.since_year,
        delay=args.delay, refresh=args.refresh,
        data_dir=Path(args.data_dir) if args.data_dir else None,
    )
    print(json.dumps({k: report[k] for k in ("total_observations", "total_documents")},
                     ensure_ascii=False))
    return 0
