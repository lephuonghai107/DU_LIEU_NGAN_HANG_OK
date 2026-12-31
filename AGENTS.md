# Quy tắc repo

- Chỉ crawl website chính thức của ngân hàng trong `config/banks.json`
  (domain + subdomain/CDN của ngân hàng). Không dùng báo chí/aggregator làm nguồn số.
- Tái sử dụng dữ liệu đã có trước khi tải mới: kiểm tra `data/documents.csv`
  và `data/observations.csv`; tài liệu không đổi (ETag/Last-Modified) không tải lại.
- Không bịa số, không nội suy. Giá trị chỉ ghi khi nhãn + số % cùng câu/dòng,
  kèm `evidence` và `source_url`. CAR tối thiểu theo quy định không phải CAR ngân hàng.
- Thiếu dữ liệu phải ghi rõ lỗi/độ phủ, không kết luận ngân hàng không công bố.
- File Excel gốc của người dùng không đưa lên repo; chỉ danh sách mã ngân hàng.
- Sửa extractor phải kèm test trong `tests/` và chạy pytest trước khi commit.
