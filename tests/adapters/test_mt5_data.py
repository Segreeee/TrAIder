"""P3.15: adattatore dati MT5 con il modulo mt5 iniettato. Solo candele chiuse, orari in UTC
ricalcolando l'offset del server a ogni chiamata, colonna spread conservata."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from adapters.mt5_data import Mt5Data
from ports import MarketData
from tests.contracts.market_data_contract import check_market_data
from tests.fakes import FakeMt5

NOW = datetime(2026, 3, 2, 12, 7, tzinfo=timezone.utc)


def _data(mt5, sleeps=None):
    return Mt5Data(mt5, clock=lambda: NOW, sleep=(sleeps.append if sleeps is not None else lambda s: None))


def test_mt5_data_honours_contract():
    check_market_data(_data(FakeMt5(NOW, offset_hours=2)), "EURUSD", "M15", 15, NOW)
    assert isinstance(_data(FakeMt5(NOW)), MarketData)


def test_fetch_skips_forming_candle():
    # Porting di ClosedCandlesTest: le barre del ciclo partono dalla posizione 1, mai dalla 0.
    # La sola lettura della posizione 0 ammessa è la sonda di 1 barra per l'offset del server.
    mt5 = FakeMt5(NOW)
    _data(mt5).closed_bars("EURUSD", "M15", 5)
    assert (1, 5) in mt5.rate_calls
    assert all(start == 1 or count == 1 for start, count in mt5.rate_calls)


def test_timestamps_converted_to_utc():
    df = _data(FakeMt5(NOW, offset_hours=2)).closed_bars("EURUSD", "M15", 3)
    # ultima barra chiusa alle 12:07 UTC: apertura 11:45 UTC
    assert df["timestamp"].iloc[-1].to_pydatetime() == datetime(2026, 3, 2, 11, 45, tzinfo=timezone.utc)


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("offset", [0, 1, 3, 5, -5])
def test_offset_off_the_rule_is_an_error_never_fresh_bars(offset, known):
    # T-020: una barra ferma da 2 ore esatte dava +0 invece di +2, e i dati vecchi sembravano attuali.
    # Vale al primo ciclo dopo un avvio (nessun offset noto) e dopo.
    mt5 = FakeMt5(NOW)
    data = _data(mt5)
    if known:
        data.closed_bars("EURUSD", "M15", 3)
    mt5.offset = offset
    with pytest.raises(RuntimeError, match="New York"):
        data.closed_bars("EURUSD", "M15", 3)


def test_terminal_catching_up_is_waited_for():
    # T-020: il 3/12 la lettura giusta è arrivata un secondo dopo quella con +0
    sleeps = []
    mt5 = FakeMt5(NOW, offset_hours=0)

    def sleep(s):
        sleeps.append(s)
        mt5.offset = 2
    df = Mt5Data(mt5, clock=lambda: NOW, sleep=sleep).closed_bars("EURUSD", "M15", 3)
    assert df["timestamp"].iloc[-1].to_pydatetime() == datetime(2026, 3, 2, 11, 45, tzinfo=timezone.utc)
    assert len(sleeps) == 1


def test_wait_for_the_right_offset_is_bounded():
    sleeps = []
    with pytest.raises(RuntimeError, match="New York"):
        _data(FakeMt5(NOW, offset_hours=0), sleeps).closed_bars("EURUSD", "M15", 3)
    assert 0 < sum(sleeps) <= 10


def test_market_closed_reuses_last_known_offset():
    mt5 = FakeMt5(NOW, offset_hours=2)
    data = _data(mt5)
    data.closed_bars("EURUSD", "M15", 3)
    mt5.market_open = False
    last = data.closed_bars("EURUSD", "M15", 3)["timestamp"].iloc[-1].to_pydatetime()
    assert last == datetime(2026, 2, 27, 11, 45, tzinfo=timezone.utc)  # 3 giorni prima, in UTC


def test_market_closed_without_known_offset_raises():
    with pytest.raises(RuntimeError, match="offset"):
        _data(FakeMt5(NOW, market_open=False)).closed_bars("EURUSD", "M15", 3)


def test_spread_column_kept():
    df = _data(FakeMt5(NOW)).closed_bars("EURUSD", "M15", 3)
    assert (df["spread"] == 7).all()


def test_unknown_timeframe_raises():
    with pytest.raises(ValueError):
        _data(FakeMt5(NOW)).closed_bars("EURUSD", "M7", 3)


def test_eur_quote_rate_uses_conversion_symbol():
    data = _data(FakeMt5(NOW))
    assert data.eur_quote_rate("USDJPY") == pytest.approx(160.010)   # EURJPY, prezzo medio
    assert data.eur_quote_rate("GBPUSD") == pytest.approx(1.10004)   # EURUSD
    assert data.eur_quote_rate("EURGBP") == pytest.approx(0.85005)   # quotata GBP -> EURGBP
    assert data.eur_quote_rate("GBPEUR") == 1.0                      # quotata già in EUR


def test_tick_returns_bid_ask():
    assert _data(FakeMt5(NOW)).tick("EURUSD") == (1.10000, 1.10008)


class _MarketWatchMt5(FakeMt5):
    """Come il vero MT5: un simbolo fuori dal Market Watch non ha tick finché non viene selezionato,
    e un simbolo inesistente presso il broker non si seleziona."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.selected: set[str] = set()

    def symbol_select(self, symbol, enable):
        if symbol not in self.ticks:
            return False
        self.selected.add(symbol)
        return True

    def symbol_info_tick(self, symbol):
        return super().symbol_info_tick(symbol) if symbol in self.selected else None


def test_conversion_symbol_selected_before_tick():
    # Primo avvio reale (P3.28): EURCAD/EURCHF non erano nel Market Watch -> "nessun tick" e ciclo fallito.
    mt5 = _MarketWatchMt5(NOW, ticks={"EURCAD": (1.50000, 1.50020)})
    assert _data(mt5).eur_quote_rate("USDCAD") == pytest.approx(1.50010)


def test_empty_tick_after_select_raises_clearly():
    # Secondo avvio reale: EURCHF appena selezionato aveva bid/ask a 0 (nessuna quotazione ancora arrivata);
    # il tick passava e l'errore usciva nel dominio come "eur_quote_rate deve essere positivo".
    mt5 = _MarketWatchMt5(NOW, ticks={"EURCHF": (0.0, 0.0)})
    with pytest.raises(RuntimeError, match="tick vuoto per EURCHF"):
        _data(mt5).eur_quote_rate("USDCHF")


class _SlowQuoteMt5(_MarketWatchMt5):
    """Terzo avvio reale: EURJPY appena selezionato ha bid/ask a 0 per qualche istante, poi arriva la quotazione."""

    def __init__(self, *a, empty_reads=2, **kw):
        super().__init__(*a, **kw)
        self.empty_reads = empty_reads

    def symbol_info_tick(self, symbol):
        t = super().symbol_info_tick(symbol)
        if t is not None and self.empty_reads > 0:
            self.empty_reads -= 1
            return t.__class__(bid=0.0, ask=0.0, time=t.time)
        return t


def test_empty_tick_waits_for_first_quote():
    sleeps = []
    mt5 = _SlowQuoteMt5(NOW, ticks={"EURJPY": (160.000, 160.020)})
    assert _data(mt5, sleeps).eur_quote_rate("USDJPY") == pytest.approx(160.010)
    assert len(sleeps) == 2 and sum(sleeps) <= 1.0  # attesa breve, non un blocco del ciclo


def test_empty_tick_gives_up_after_about_one_second():
    sleeps = []
    mt5 = _SlowQuoteMt5(NOW, ticks={"EURJPY": (160.000, 160.020)}, empty_reads=1000)
    with pytest.raises(RuntimeError, match="tick vuoto per EURJPY"):
        _data(mt5, sleeps).eur_quote_rate("USDJPY")
    assert 0 < sum(sleeps) <= 1.0


def test_tick_unknown_symbol_raises_clearly():
    with pytest.raises(RuntimeError, match="simbolo non disponibile: EURXYZ"):
        _data(_MarketWatchMt5(NOW)).tick("EURXYZ")


class _DstMt5(FakeMt5):
    """Server a "New York + 7" che attraversa il cambio dell'ora legale USA del 2027-03-14: ogni barra ha il suo
    offset (le barre prima del cambio sono a +2, quelle dopo a +3)."""

    def copy_rates_from_pos(self, symbol, tf, start, count):
        from domain.clock import ny_close_offset_hours
        self.rate_calls.append((start, count))
        step = self._TF_SECONDS[tf]
        forming = int(self.now.timestamp()) // step * step
        opens_utc = forming - step * (start + np.arange(count)[::-1])
        times = [int(t) + 3600 * ny_close_offset_hours(datetime.fromtimestamp(int(t), timezone.utc))
                 for t in opens_utc]
        dtype = [("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
                 ("close", "f8"), ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")]
        return np.array([(t, 1.1, 1.1004, 1.0996, 1.1, 100, 7, 0) for t in times], dtype=dtype)


def test_bars_across_dst_change_keep_true_utc():
    # T-011: con l'offset di adesso (+3) applicato a tutte le barre, quelle prima del cambio slittavano di un'ora
    now = datetime(2027, 3, 15, 12, 7, tzinfo=timezone.utc)
    df = Mt5Data(_DstMt5(now), clock=lambda: now, sleep=lambda s: None).closed_bars("EURUSD", "M15", 400)
    expected = pd.date_range(end=datetime(2027, 3, 15, 11, 45, tzinfo=timezone.utc), periods=400, freq="15min")
    assert list(df["timestamp"]) == list(expected)


class _LateBarMt5(FakeMt5):
    """Il terminale riceve il primo tick della barra nuova con qualche secondo di ritardo: le prime letture
    vedono ancora come "in formazione" la barra precedente."""

    def __init__(self, *a, late_reads=2, **kw):
        super().__init__(*a, **kw)
        self.late_reads = late_reads

    def copy_rates_from_pos(self, symbol, tf, start, count):
        rates = super().copy_rates_from_pos(symbol, tf, start, count)
        if self.late_reads > 0:
            if start == 1:  # la lettura delle barre chiuse consuma un ritardo
                self.late_reads -= 1
            rates = rates.copy()
            rates["time"] -= self._TF_SECONDS[tf]
        return rates


JUST_CLOSED = datetime(2026, 3, 2, 12, 0, 10, tzinfo=timezone.utc)  # lo scheduler parte 10 s dopo la chiusura


def _late(late_reads, sleeps):
    mt5 = _LateBarMt5(JUST_CLOSED, late_reads=late_reads)
    return Mt5Data(mt5, clock=lambda: JUST_CLOSED, sleep=sleeps.append)


def test_one_bar_late_waits_for_the_new_bar():
    # review P7.01: USDCAD e USDCHF erano finiti in errore con la barra nuova in ritardo di pochi secondi
    sleeps = []
    df = _late(2, sleeps).closed_bars("EURUSD", "M15", 3)
    assert df["timestamp"].iloc[-1].to_pydatetime() == datetime(2026, 3, 2, 11, 45, tzinfo=timezone.utc)
    assert len(sleeps) == 2 and sum(sleeps) <= 10


def test_one_bar_late_gives_up_after_the_wait_budget():
    sleeps = []
    df = _late(1000, sleeps).closed_bars("EURUSD", "M15", 3)
    assert df["timestamp"].iloc[-1].to_pydatetime() == datetime(2026, 3, 2, 11, 30, tzinfo=timezone.utc)
    assert 0 < sum(sleeps) <= 10  # poi decide run_once: ciclo in errore, mai dati vecchi


def test_closed_market_does_not_wait():
    sleeps = []
    mt5 = FakeMt5(NOW)
    data = _data(mt5, sleeps)
    data.closed_bars("EURUSD", "M15", 3)  # offset noto da una lettura a mercato aperto
    mt5.market_open = False                # poi il weekend: barre vecchie di giorni, nessuna attesa
    data.closed_bars("EURUSD", "M15", 3)
    assert sleeps == []


class _DroppedMt5(FakeMt5):
    """Terminale che ha perso la connessione: symbol_select fallisce finché non ci si ricollega."""

    def __init__(self, now, reconnects=True):
        super().__init__(now)
        self.connected, self.reconnects, self.shutdowns = False, reconnects, 0

    def symbol_select(self, symbol, enable):
        return self.connected

    def shutdown(self):
        self.shutdowns += 1


def test_lost_connection_is_restored_once_before_failing():
    # 2026-11-26: il terminale ha perso la connessione e il demone ha archiviato errori per tre giorni
    mt5 = _DroppedMt5(NOW)

    def reconnect():
        mt5.connected = mt5.reconnects
        return mt5.reconnects
    data = Mt5Data(mt5, clock=lambda: NOW, sleep=lambda s: None, reconnect=reconnect)
    assert len(data.closed_bars("EURUSD", "M15", 5)) == 5 and mt5.shutdowns == 1

    down = _DroppedMt5(NOW, reconnects=False)
    data = Mt5Data(down, clock=lambda: NOW, sleep=lambda s: None, reconnect=lambda: False)
    with pytest.raises(RuntimeError, match="simbolo non disponibile"):
        data.closed_bars("EURUSD", "M15", 5)
