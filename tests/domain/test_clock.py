"""P3.04 (T-007): stima dello scarto tra ora del server MT5 e UTC, senza rete né terminale.

MT5 restituisce il campo `time` delle barre come epoch nell'ora del server (non UTC).
L'apertura della barra in formazione, confrontata con l'ora UTC corrente, rivela lo scarto.
"""
from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.clock import server_offset_hours, to_utc

NOW = datetime(2026, 11, 23, 10, 7, 30, tzinfo=timezone.utc)


def _forming_bar_open(now_utc: datetime, offset_h: int, tf_min: int) -> int:
    """Epoch 'ora del server' dell'apertura della barra in formazione."""
    server_naive_epoch = int(now_utc.timestamp()) + offset_h * 3600
    return server_naive_epoch - server_naive_epoch % (tf_min * 60)


@pytest.mark.parametrize("offset", [0, 2, 3])
def test_offset_zero_plus2_plus3(offset):
    assert server_offset_hours(_forming_bar_open(NOW, offset, 15), NOW, 15) == offset


def test_offset_negative():
    assert server_offset_hours(_forming_bar_open(NOW, -5, 15), NOW, 15) == -5


def test_returns_none_when_bar_too_old():
    stale = _forming_bar_open(NOW - timedelta(days=2, minutes=37), 2, 15)  # weekend, mercato chiuso
    assert server_offset_hours(stale, NOW, 15) is None


def test_rejects_naive_now():
    with pytest.raises(ValueError):
        server_offset_hours(0, datetime(2026, 1, 1), 15)


@given(
    seconds=st.integers(min_value=0, max_value=10 * 365 * 86400),
    offset=st.integers(min_value=-12, max_value=14),
    tf=st.sampled_from([1, 5, 15, 30]),
)
def test_offset_recovered_for_any_time(seconds, offset, tf):
    now = datetime(2020, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)
    assert server_offset_hours(_forming_bar_open(now, offset, tf), now, tf) == offset


@given(epoch=st.integers(min_value=0, max_value=2_000_000_000), offset=st.integers(min_value=-12, max_value=14))
def test_roundtrip_to_utc(epoch, offset):
    assert to_utc(epoch + offset * 3600, offset) == datetime.fromtimestamp(epoch, tz=timezone.utc)


def test_ny_close_offset_follows_us_dst():
    # T-011: server MT5 a "New York + 7" (MetaQuotes, Pepperstone): UTC+2 d'inverno, UTC+3 con l'ora legale USA
    from domain.clock import ny_close_offset_hours
    utc = timezone.utc
    assert ny_close_offset_hours(datetime(2026, 11, 23, 12, tzinfo=utc)) == 2   # misurato il 2026-11-22
    assert ny_close_offset_hours(datetime(2027, 3, 13, 12, tzinfo=utc)) == 2
    assert ny_close_offset_hours(datetime(2027, 3, 15, 12, tzinfo=utc)) == 3   # dopo il 14 marzo 2027
    assert ny_close_offset_hours(datetime(2026, 7, 1, 12, tzinfo=utc)) == 3


@pytest.mark.parametrize("ny, closed", [
    ((2026, 11, 27, 16, 59), False), ((2026, 11, 27, 17, 0), True),   # venerdì: chiude alle 17:00 di New York
    ((2026, 11, 28, 12, 0), True),                                    # sabato
    ((2026, 11, 29, 16, 59), True), ((2026, 11, 29, 17, 0), False),   # domenica: riapre alle 17:00
    ((2026, 7, 5, 17, 0), False), ((2026, 11, 30, 3, 0), False)])     # con e senza ora legale; lunedì
def test_fx_closed_follows_new_york_weekend(ny, closed):
    from domain.clock import NEW_YORK, fx_closed
    assert fx_closed(datetime(*ny, tzinfo=NEW_YORK).astimezone(timezone.utc)) is closed
