from datetime import date, datetime

from timeutil import kst_today


def test_kst_date_rolls_over_at_15_utc():
    assert kst_today(datetime(2026, 10, 24, 14, 59)) == date(2026, 10, 24)
    assert kst_today(datetime(2026, 10, 24, 15, 0)) == date(2026, 10, 25)   # KST 00:00
    assert kst_today(datetime(2026, 10, 24, 21, 0)) == date(2026, 10, 25)   # KST 06:00


def test_defaults_to_current_utc_clock(monkeypatch):
    import timeutil
    monkeypatch.setattr(timeutil, '_utcnow', lambda: datetime(2030, 1, 1, 21, 0))
    assert kst_today() == date(2030, 1, 2)
