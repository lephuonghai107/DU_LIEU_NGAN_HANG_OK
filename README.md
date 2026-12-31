# DU_LIEU_NGAN_HANG_OK

Crawl dữ liệu công bố **chính thức** của 28 ngân hàng trong `Demo_Camel.xlsx`
(ABB, ACB, BAB, BID, BVB, CTG, EIB, HDB, KLB, LPB, MBB, MSB, NAB, NVB, OCB,
PCB, PGB, SGB, SHB, SSB, STB, TCB, TPB, VAB, VBB, VCB, VIB, VPB) từ website
của chính các ngân hàng:

- **Tỷ lệ an toàn vốn (CAR)** và CAR cấp 1 — trang quản trị rủi ro / công bố
  thông tin theo Thông tư 41/2016/TT-NHNN và Thông tư 14/2025/TT-NHNN
  (kỳ 30/06 và 31/12), tách riêng lẻ / hợp nhất.
- **Báo cáo thường niên** — danh mục tài liệu + trích CAR trong báo cáo.
- **Lãi suất cho vay bình quân** (toàn hàng / KHCN / KHDN),
  **lãi suất huy động (tiền gửi) bình quân** và **chênh lệch** hai lãi suất
  bình quân, theo tháng.

Ví dụ mẫu (SeABank): quản trị rủi ro
`seabank.com.vn/nha-dau-tu/quan-tri-rui-ro`, báo cáo thường niên
`seabank.com.vn/nha-dau-tu/bao-cao-thuong-nien`, công bố lãi suất cho vay
`seabank.com.vn/tin-tuc/cong-bo-lai-suat-cho-vay/khach-hang-ca-nhan`.
Mỗi ngân hàng có seed URL riêng trong `config/banks.json`; ngân hàng chưa có
seed chuyên mục được crawl từ trang chủ + sitemap và lọc theo từ khóa công bố.

## Nguyên tắc dữ liệu

1. **Nguồn chính thức là chính**: domain của ngân hàng (kèm subdomain/CDN của ngân
   hàng). Không lấy số từ báo chí, CafeF, Vietstock hay bản sao bên thứ ba.
2. **Không bịa số**: một giá trị chỉ được ghi khi nhãn chỉ tiêu và số % nằm
   cùng câu/dòng bảng. Mức CAR tối thiểu theo quy định (8%) không phải CAR
   của ngân hàng và bị loại. Mỗi dòng có `evidence` (câu/dòng gốc) và
   `source_url` để kiểm chứng một click.
3. **Tái sử dụng trước, tải mới sau**: tài liệu đã có trong
   `data/documents.csv` được kiểm tra bằng ETag/Last-Modified; không đổi thì
   không tải lại, không trích lại. `--refresh` mới tải lại toàn bộ.
4. **Thiếu ≠ không công bố**: ngân hàng chưa có số được ghi rõ trong
   `data/coverage_by_bank.csv` kèm lỗi crawl (403, JS-render, geo-restrict…)
   trong `data/documents.csv` / `data/run_report.json`, không suy diễn.
5. Lãi suất huy động bình quân suy ra từ `cho vay − chênh lệch` chỉ khi cùng
   kỳ, cùng phân khúc và ngân hàng không công bố trực tiếp; luôn gắn
   `derived=lending_minus_spread`, `confidence=low`.

## Chạy

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m bank_crawler banks                 # 28 ngân hàng + seed
PYTHONPATH=src python -m bank_crawler crawl --tickers SSB   # một ngân hàng
PYTHONPATH=src python -m bank_crawler crawl                 # cả 28, 120 trang/ngân hàng
PYTHONPATH=src python -m bank_crawler crawl --max-pages 200 --since-year 2023
PYTHONPATH=src python -m bank_crawler coverage              # độ phủ hiện tại
PYTHONPATH=src python -m pytest tests -q
```

GitHub Actions (`.github/workflows/crawl.yml`) chạy tự động **thứ Hai hằng
tuần 09:00 giờ Việt Nam** (lãi suất bình quân công bố theo tháng, CAR theo
nửa năm) và commit `data/` khi có thay đổi; cũng chạy tay được với tham số
mã ngân hàng / số trang.

## Đầu ra (`data/`)

| File | Nội dung |
|---|---|
| `observations.csv` | Mọi quan sát: mã, chỉ tiêu, giá trị %, kỳ, phạm vi (riêng lẻ/hợp nhất), phân khúc (KHCN/KHDN/toàn hàng), độ tin cậy, bằng chứng, URL nguồn |
| `latest_by_bank.csv` / `.json` | Giá trị mới nhất từng ngân hàng cho CAR, cho vay BQ, huy động BQ, chênh lệch + kỳ + nguồn |
| `coverage_by_bank.csv` | Độ phủ từng ngân hàng: số quan sát, kỳ mới nhất, số báo cáo thường niên, lỗi |
| `documents.csv` | Danh mục tài liệu đã crawl: loại, tiêu đề, URL, trạng thái, hash, ETag (nền cho tái sử dụng) |
| `du_lieu_ngan_hang.xlsx` | Bản Excel 4 sheet: Latest / Observations / Documents / Coverage |
| `run_report.json` | Báo cáo lần crawl gần nhất theo ngân hàng |

Chỉ tiêu (`metric`): `car`, `car_tier1`, `avg_lending_rate`,
`avg_deposit_rate`, `rate_spread`.

## Giới hạn đã biết

- Một số website render bằng JS (ACB, HDBank, MB, Nam A Bank, Sacombank,
  VPBank…) hoặc chặn theo vùng (KienlongBank): crawler HTML tĩnh có thể chỉ
  lấy được một phần; lỗi được ghi trong `documents.csv`, không che giấu.
- CAR trong báo cáo thường niên dạng bảng ảnh/scan không trích được bằng
  text; khi đó dùng bản công bố CAR PDF theo Thông tư 41/14.
- Thêm ngân hàng/seed: sửa `config/banks.json` (domain chính thức + seed
  chuyên mục nếu có), không cần sửa code.
