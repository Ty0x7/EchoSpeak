from ledger.engine import close_period, convert_cents, period_of

RATES = {"EUR": 10_000, "USD": 9_250}
ENTRIES = [
    {"day": "2026-01-05", "cents": 10_000, "currency": "EUR", "side": "debit"},
    {"day": "2026-01-17", "cents": 2_162, "currency": "USD", "side": "credit"},
    {"day": "2026-01-31", "cents": 5_000, "currency": "EUR", "side": "credit"},
    {"day": "2026-02-01", "cents": 7_000, "currency": "EUR", "side": "debit"},
    {"day": "2026-01-20", "cents": 1_000, "currency": "EUR", "side": "debit"},
]


def test_conversion_rounds_half_up():
    assert convert_cents(2_162, 9_250) == 2_000  # 1,999.85 cents
    assert convert_cents(10_000, 10_000) == 10_000


def test_the_last_day_of_a_month_is_in_that_month():
    assert period_of("2026-01-31") == "2026-01"
    assert period_of("2026-12-31") == "2026-12"
    assert period_of("2026-02-01") == "2026-02"


def test_january_close():
    result = close_period(ENTRIES, "2026-01", RATES)
    assert result == {"period": "2026-01", "debit": 11_000, "credit": 7_000, "balance": 4_000}
