"""Krok 2: pobranie dziennych notowań z Yahoo Finance dla spółek z universe.csv.

* ceny są skorygowane o splity i dywidendy (auto_adjust=True),
* Yahoo dodaje wiersze w dni bez sesji (np. 1 stycznia, z wolumenem 0
  i przepisaną ceną). Kalendarz sesji wyznaczamy więc z samych danych:
  dzień jest sesją, jeśli handel (wolumen > 0) był w nim dla co najmniej
  połowy spółek,
* dla każdej spółki sprawdzamy ciągłość danych w Yahoo na tym kalendarzu.

Wynik:
  data/gpw_daily_2010_2026.csv  dane spółek, które przeszły kontrolę ciągłości (format długi)
  data/continuity_report.csv    metryki ciągłości dla wszystkich spółek
Surowe dane z Yahoo są cache'owane w data/raw/yahoo_raw.csv (--refresh pobiera je od nowa).
"""

import argparse
import time
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

from common import END_DATE, HISTORY_CSV, RAW_DIR, REPORT_CSV, START_DATE, UNIVERSE_CSV, yahoo_session

RAW_YAHOO_CSV = RAW_DIR / "yahoo_raw.csv"
BATCH_SIZE = 25

# Progi kontroli ciągłości (w sesjach giełdowych).
MAX_START_DELAY_SESSIONS = 5  # dane w Yahoo muszą zaczynać się najpóźniej w 6. sesji zakresu
MAX_GAP_SESSIONS = 5  # najdłuższa dopuszczalna dziura w danych Yahoo
SESSION_MIN_TRADING_SHARE = 0.5


def download_raw(tickers: list[str]) -> pd.DataFrame:
    session = yahoo_session()
    end_exclusive = (date.fromisoformat(END_DATE) + timedelta(days=1)).isoformat()
    frames = []
    for i in range(0, len(tickers), BATCH_SIZE):
        batch = tickers[i : i + BATCH_SIZE]
        print(f"  pobieranie {i + 1}-{i + len(batch)} z {len(tickers)}")
        wide = yf.download(
            batch,
            start=START_DATE,
            end=end_exclusive,
            auto_adjust=True,
            group_by="ticker",
            session=session,
            progress=False,
            threads=True,
        )
        for t in batch:
            if t not in wide.columns.get_level_values(0):
                continue
            df = wide[t].dropna(how="all").reset_index()
            df.columns = [c.lower() for c in df.columns]
            df.insert(1, "ticker", t)
            frames.append(df)
        time.sleep(2)
    raw = pd.concat(frames, ignore_index=True)
    raw["date"] = pd.to_datetime(raw["date"]).dt.tz_localize(None).dt.normalize()
    return raw[["date", "ticker", "open", "high", "low", "close", "volume"]]


def session_calendar(raw: pd.DataFrame) -> pd.DatetimeIndex:
    n_tickers = raw["ticker"].nunique()
    trading = raw[raw["volume"] > 0].groupby("date")["ticker"].nunique()
    return pd.DatetimeIndex(sorted(trading[trading >= SESSION_MIN_TRADING_SHARE * n_tickers].index))


def longest_run(mask: pd.Series) -> int:
    """Najdłuższy ciąg wartości True."""
    best = cur = 0
    for v in mask:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def continuity_report(raw: pd.DataFrame, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    rows = []
    for ticker, df in raw.groupby("ticker"):
        s = df.set_index("date")["close"].reindex(calendar)
        valid = s.notna()
        first = s.first_valid_index()
        last = s.last_valid_index()
        if first is None:  # brak jakichkolwiek danych w dniach sesji
            rows.append({"ticker": ticker, "start_delay_sessions": len(calendar),
                         "longest_gap_sessions": len(calendar)})
            continue
        start_delay = int(calendar.get_loc(first))
        inner = valid.loc[first:last]
        vol = df.set_index("date")["volume"].reindex(calendar).loc[first:last]
        rows.append(
            {
                "ticker": ticker,
                "first_date": first.date(),
                "last_date": last.date(),
                "start_delay_sessions": start_delay,
                "missing_sessions": int((~inner).sum()),
                "longest_gap_sessions": longest_run(~inner),
                "zero_volume_share": round(float((vol.fillna(0) == 0).mean()), 4),
            }
        )
    rep = pd.DataFrame(rows)
    rep["ok_start"] = rep["start_delay_sessions"] <= MAX_START_DELAY_SESSIONS
    rep["ok_end"] = rep["last_date"] == calendar[-1].date()
    rep["ok_gaps"] = rep["longest_gap_sessions"] <= MAX_GAP_SESSIONS
    rep["passed"] = rep["ok_start"] & rep["ok_end"] & rep["ok_gaps"]
    return rep


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true", help="pobierz dane z Yahoo od nowa")
    args = parser.parse_args()

    universe = pd.read_csv(UNIVERSE_CSV)
    universe = universe[universe["yahoo_ticker"].notna()]
    tickers = universe["yahoo_ticker"].tolist()

    if args.refresh or not RAW_YAHOO_CSV.exists():
        print(f"Pobieranie {len(tickers)} spółek z Yahoo Finance...")
        raw = download_raw(tickers)
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        raw.to_csv(RAW_YAHOO_CSV, index=False)
    else:
        print(f"Używam cache: {RAW_YAHOO_CSV}")
        raw = pd.read_csv(RAW_YAHOO_CSV, parse_dates=["date"])

    missing = sorted(set(tickers) - set(raw["ticker"]))
    if missing:
        print(f"Brak danych w Yahoo dla: {', '.join(missing)}")

    calendar = session_calendar(raw)
    print(f"Kalendarz sesji: {len(calendar)} sesji ({calendar[0].date()} .. {calendar[-1].date()})")

    report = continuity_report(raw, calendar)
    report = universe[["isin", "name_end", "yahoo_ticker"]].merge(
        report, left_on="yahoo_ticker", right_on="ticker", how="left"
    ).drop(columns="ticker")
    report["passed"] = report["passed"].fillna(False).astype(bool)
    report.to_csv(REPORT_CSV, index=False)

    passed = report[report["passed"]]
    failed = report[~report["passed"]]
    print(f"\nKontrola ciągłości: przeszło {len(passed)}, odrzucono {len(failed)}")
    if len(failed):
        cols = ["name_end", "yahoo_ticker", "first_date", "last_date", "start_delay_sessions",
                "longest_gap_sessions", "ok_start", "ok_end", "ok_gaps"]
        print(failed[cols].to_string(index=False))

    history = raw[raw["ticker"].isin(passed["yahoo_ticker"]) & raw["date"].isin(calendar)]
    history = history.merge(
        universe[["yahoo_ticker", "isin"]], left_on="ticker", right_on="yahoo_ticker"
    ).drop(columns="yahoo_ticker")
    history = history[["date", "ticker", "isin", "open", "high", "low", "close", "volume"]]
    history = history.sort_values(["ticker", "date"]).reset_index(drop=True)
    history.to_csv(HISTORY_CSV, index=False, date_format="%Y-%m-%d")
    print(f"\nZapisano {HISTORY_CSV}: {len(history)} wierszy, {history['ticker'].nunique()} spółek")
    print(f"Zapisano {REPORT_CSV}")


if __name__ == "__main__":
    main()
