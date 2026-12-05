"""Krok 3: czyszczenie danych pobranych z Yahoo (wynik kroku 2).

Kolejność:
  1. Uszkodzone dni: sesje, w których dla dużej części spółek notowania są
     wewnętrznie sprzeczne (high poniżej open/close/low albo low powyżej
     open/close/high). To błąd po stronie Yahoo dotyczący całego rynku,
     więc usuwamy te sesje dla WSZYSTKICH spółek. Kalendarz pozostaje wspólny.
  2. Spółki z ceną zamknięcia <= 0 (efekt korekty o dywidendy w auto_adjust).
  3. Spółki o małej płynności: zbyt duży odsetek sesji bez żadnej transakcji.
  4. Spółki z nierealnymi dziennymi zmianami ceny (|zwrot| > MAX_ABS_DAILY_RETURN).
  5. Pojedyncze wiersze, które po krokach 1-4 nadal mają sprzeczne OHLC, są
     tylko raportowane (nie usuwamy ich, żeby nie robić dziur w szeregach).

Wejście: data/gpw_daily_2010_2026.csv
Wynik:   data/gpw_daily_2010_2026_clean.csv
         data/cleaning_report.csv (każda usunięta spółka i powód)
"""

import pandas as pd

from common import DATA_DIR, HISTORY_CSV

CLEAN_CSV = DATA_DIR / "gpw_daily_2010_2026_clean.csv"
CLEANING_REPORT_CSV = DATA_DIR / "cleaning_report.csv"

BAD_DAY_MIN_SHARE = 0.10  # sesja uszkodzona, jeśli sprzeczne OHLC ma >= 10% spółek
MAX_ZERO_VOLUME_SHARE = 0.20  # maks. odsetek sesji bez handlu
MAX_ABS_DAILY_RETURN = 0.50  # maks. |dzienna zmiana ceny zamknięcia|
EPS = 1e-9


def inconsistent_ohlc(d: pd.DataFrame) -> pd.Series:
    hi = d[["open", "close", "low"]].max(axis=1)
    lo = d[["open", "close", "high"]].min(axis=1)
    return (d["high"] < hi - EPS) | (d["low"] > lo + EPS)


def main() -> None:
    d = pd.read_csv(HISTORY_CSV, parse_dates=["date"])
    n_tickers, n_sessions = d["ticker"].nunique(), d["date"].nunique()
    print(f"Wejście: {len(d)} wierszy, {n_tickers} spółek, {n_sessions} sesji")
    removed: list[dict] = []

    # 1. Uszkodzone dni
    d["bad"] = inconsistent_ohlc(d)
    share = d.groupby("date")["bad"].mean()
    bad_days = share[share >= BAD_DAY_MIN_SHARE]
    print(f"\n1. Uszkodzone sesje (>= {BAD_DAY_MIN_SHARE:.0%} spółek ze sprzecznym OHLC): {len(bad_days)}")
    for day, s in bad_days.items():
        print(f"   {day.date()}: {s:.0%} spółek")
    d = d[~d["date"].isin(bad_days.index)].drop(columns="bad")

    # 2. Ceny <= 0
    nonpos = d[d["close"] <= 0].groupby("ticker").size()
    for t, n in nonpos.items():
        removed.append({"ticker": t, "reason": "cena <= 0", "detail": f"{n} sesji"})
    print(f"\n2. Spółki z ceną <= 0: {len(nonpos)} {list(nonpos.index)}")
    d = d[~d["ticker"].isin(nonpos.index)]

    # 3. Płynność
    zv = d.groupby("ticker")["volume"].apply(lambda v: (v == 0).mean())
    illiquid = zv[zv > MAX_ZERO_VOLUME_SHARE].sort_values(ascending=False)
    for t, s in illiquid.items():
        removed.append({"ticker": t, "reason": "mała płynność", "detail": f"{s:.1%} sesji bez handlu"})
    print(f"\n3. Spółki z > {MAX_ZERO_VOLUME_SHARE:.0%} sesji bez handlu: {len(illiquid)}")
    for t, s in illiquid.items():
        print(f"   {t}: {s:.1%}")
    d = d[~d["ticker"].isin(illiquid.index)]

    # 4. Nierealne skoki ceny
    d = d.sort_values(["ticker", "date"])
    ret = d.groupby("ticker")["close"].pct_change()
    jumps = d.assign(ret=ret)[ret.abs() > MAX_ABS_DAILY_RETURN]
    print(f"\n4. Spółki z |dzienną zmianą| > {MAX_ABS_DAILY_RETURN:.0%}: {jumps['ticker'].nunique()}")
    for t, g in jumps.groupby("ticker"):
        worst = g.loc[g["ret"].abs().idxmax()]
        detail = f"{len(g)} przypadków, największy {worst['ret']:+.0%} ({worst['date'].date()})"
        removed.append({"ticker": t, "reason": "skok ceny", "detail": detail})
        print(f"   {t}: {detail}")
    d = d[~d["ticker"].isin(jumps["ticker"])]

    # 5. Pozostałe pojedyncze sprzeczności (tylko raport)
    leftover = d[inconsistent_ohlc(d)]
    print(f"\n5. Pozostałe wiersze ze sprzecznym OHLC (zostawione): {len(leftover)}")
    if len(leftover):
        print(leftover["date"].dt.date.value_counts().head(10).to_string())

    d = d.reset_index(drop=True)
    d.to_csv(CLEAN_CSV, index=False, date_format="%Y-%m-%d")
    pd.DataFrame(removed).to_csv(CLEANING_REPORT_CSV, index=False)
    print(
        f"\nWynik: {len(d)} wierszy, {d['ticker'].nunique()} spółek, {d['date'].nunique()} sesji\n"
        f"Zapisano {CLEAN_CSV}\nZapisano {CLEANING_REPORT_CSV}"
    )


if __name__ == "__main__":
    main()
