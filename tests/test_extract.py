import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bank_crawler.discover import classify_document, score_link
from bank_crawler.extract import derive_deposit_from_spread, extract_observations
from bank_crawler.normalize import extract_period, parse_percent


def obs(text, title="", ticker="SSB"):
    return extract_observations(ticker=ticker, text=text, title=title,
                                source_url="https://example.vn/x")


def test_seabank_spread_sentence():
    text = ("Mức chênh lệch lãi suất tiền gửi và cho vay bình quân toàn hàng "
            "của SeABank thời điểm 31/08/2026 là 3,37%. Trân trọng!")
    found = obs(text, "Công bố chênh lệch lãi suất ngày 31/08/2026")
    assert len(found) == 1
    assert found[0].metric == "rate_spread"
    assert found[0].value_pct == 3.37
    assert found[0].period_end == "2026-08-31"
    assert found[0].segment == "toan_hang"
    assert found[0].confidence == "high"


def test_car_consolidated_annual_report():
    text = ("Tại ngày 31/12/2025, tỷ lệ an toàn vốn (CAR) hợp nhất đạt 13,39%, "
            "cao hơn mức tối thiểu theo quy định.")
    found = obs(text, "Báo cáo thường niên 2025")
    car = [o for o in found if o.metric == "car"]
    assert len(car) == 1 and car[0].value_pct == 13.39 and car[0].scope == "hop_nhat"


def test_regulatory_minimum_is_not_bank_car():
    text = "Tỷ lệ an toàn vốn tối thiểu theo quy định là 8%."
    assert [o for o in obs(text) if o.metric == "car"] == []


def test_average_lending_rate_segment_and_month():
    text = ("Ngân hàng công bố lãi suất cho vay KHCN bình quân tháng 11 năm 2026 "
            "là 8,25%/năm.")
    found = obs(text, "Công bố lãi suất cho vay KHCN tháng 11/2026")
    assert found[0].metric == "avg_lending_rate"
    assert found[0].value_pct == 8.25
    assert found[0].segment == "khcn"
    assert found[0].period_end == "2026-11-30"


def test_average_deposit_rate():
    text = "Lãi suất huy động bình quân tháng 10/2026 là 4,62%/năm."
    found = obs(text)
    assert found[0].metric == "avg_deposit_rate" and found[0].value_pct == 4.62


def test_no_label_no_guess():
    assert obs("Lãi suất tăng lên 9,5% trong tháng này.") == []


def test_derived_deposit_is_labelled():
    lending = obs("Lãi suất cho vay bình quân tháng 08/2026 là 8,10%.")
    spread = obs("Chênh lệch lãi suất tiền gửi và cho vay bình quân "
                 "thời điểm 31/08/2026 là 3,37%.")
    derived = derive_deposit_from_spread(lending + spread)
    assert len(derived) == 1
    assert derived[0].value_pct == 4.73
    assert derived[0].derived == "lending_minus_spread"
    assert derived[0].confidence == "low"


def test_period_and_percent_parsing():
    assert extract_period("kỳ 30/06/2026") == ("30/06/2026", "2026-06-30")
    assert extract_period("tháng 11/2026")[1] == "2026-11-30"
    assert extract_period("quý III/2026")[1] == "2026-09-30"
    assert parse_percent("13,39") == 13.39
    assert parse_percent("1.234,5") == 1234.5


def test_link_scoring_and_classification():
    assert score_link("https://www.seabank.com.vn/nha-dau-tu/quan-tri-rui-ro") >= 70
    assert classify_document(
        "https://www.seabank.com.vn/nha-dau-tu/bao-cao-thuong-nien") == "annual_report"
    assert classify_document(
        "https://x.vn/cong-bo-thong-tin-ty-le-an-toan-von-ky-30062026") == "car_disclosure"


def test_floor_phrasing_rejected_and_circular_year_ignored():
    assert obs("Chỉ số an toàn vốn (CAR) duy trì trên 12% trong năm 2025.") == []
    found = obs("Theo Thông tư 41/2016/TT-NHNN, tỷ lệ an toàn vốn hợp nhất là 13,39%.",
                "Báo cáo thường niên 2025")
    assert found[0].period_end == "2025-12-31"


def test_filename_period_patterns():
    assert extract_period("Cong bo LSCV Binh quan KHDN 032026.pdf")[1] == "2026-03-31"
    assert extract_period("LAI SUAT T11.2026.pdf")[1] == "2026-11-30"


def test_english_average_rate_labels():
    text = ("Average lending interest rate 8,65%/year\n"
            "Average deposit interest rate 5,12%/year\n"
            "Interest rate spread 3,53%")
    obs = extract_observations(ticker="OCB", text=text, title="Lai suat 06/2026",
                               source_url="https://ocb.com.vn/en/tools/lai-suat",
                               source_type="html", retrieved_at="2026-12-31")
    got = {o.metric: o.value_pct for o in obs}
    assert got == {"avg_lending_rate": 8.65, "avg_deposit_rate": 5.12,
                   "rate_spread": 3.53}


def test_iso_filename_period():
    assert extract_period("SeABank_CAR_2026.06.30.pdf") == ("30/06/2026", "2026-06-30")


def test_minimum_car_rejected_english():
    assert obs("Minimum CAR 8,0%", "Pillar 3 31/12/2025", ticker="VIB") == []
    assert obs("CAR hợp nhất khoảng 14%", "IR 2026", ticker="VPB") == []


def test_six_month_period():
    assert extract_period("Báo cáo tỷ lệ an toàn vốn 6 tháng đầu năm 2026") == ("30/06/2026", "2026-06-30")


def test_column_major_car_table_shb():
    text = "\n".join([
        "Chỉ tiêu", "Riêng lẻ", "Hợp nhất", "Vốn tự có",
        "Tỷ lệ vốn cấp 1 (=A1/B)", "Tỷ lệ an toàn vốn (=A/B)",
        "94.201.658", "73.964.966", "817.364.792", "9,05%", "11,53%",
        "98.451.108", "75.019.055", "833.733.768", "9,00%", "11,81%"])
    found = obs(text, "Báo cáo tỷ lệ an toàn vốn 6 tháng đầu năm 2026", ticker="SHB")
    got = {(o.metric, o.scope): o.value_pct for o in found}
    assert got == {("car_tier1", "rieng_le"): 9.05, ("car", "rieng_le"): 11.53,
                   ("car_tier1", "hop_nhat"): 9.0, ("car", "hop_nhat"): 11.81}
    assert all(o.period_end == "2026-06-30" for o in found)
