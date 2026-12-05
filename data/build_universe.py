"""Krok 1: wybór spółek notowanych na GPW nieprzerwanie od 2010-01 do 2026-11.

Źródło: oficjalne archiwum notowań GPW (https://www.gpw.pl/archiwum-notowan),
które dla danej sesji zwraca plik XLS ze wszystkimi notowanymi akcjami.

Metoda:
  * dla każdego miesiąca w zakresie pobieramy pierwszą sesję miesiąca,
    a dodatkowo ostatnią sesję zakresu (END_DATE),
  * spółkę (identyfikowaną po ISIN, więc zmiany nazw nie przeszkadzają)
    zostawiamy tylko, jeśli występuje we WSZYSTKICH pobranych sesjach.
    Dzięki temu odpadają też spółki, które w międzyczasie zeszły z giełdy
    i wróciły na nią później,
  * ISIN mapujemy na ticker Yahoo Finance (sufiks .WA) wyszukiwarką Yahoo.

Wynik: data/universe.csv
Pliki XLS z GPW są cache'owane w data/raw/gpw/ (ponowne uruchomienie ich nie pobiera).
"""

import time
from datetime import date, timedelta

import pandas as pd
import requests
import yfinance as yf

from common import END_DATE, RAW_DIR, START_DATE, UNIVERSE_CSV, yahoo_session

GPW_URL = "https://www.gpw.pl/archiwum-notowan"
GPW_DIR = RAW_DIR / "gpw"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept-Language": "pl-PL,pl",
}


def fetch_gpw_session(day: date, http: requests.Session) -> pd.DataFrame | None:
    """Notowania akcji z danej sesji albo None, jeśli tego dnia nie było sesji."""
    cache = GPW_DIR / f"{day.isoformat()}.xls"
    no_session_marker = GPW_DIR / f"{day.isoformat()}.nosession"
    if no_session_marker.exists():
        return None
    if not cache.exists():
        params = {"fetch": 1, "type": 10, "instrument": "", "date": day.strftime("%d-%m-%Y")}
        for attempt in range(5):
            try:
                resp = http.get(GPW_URL, params=params, timeout=30)
                resp.raise_for_status()
                break
            except requests.RequestException:
                # GPW co jakiś czas zrywa połączenie, więc ponawiamy.
                time.sleep(3 * (attempt + 1))
        else:
            raise RuntimeError(f"Nie udało się pobrać sesji {day} z GPW")
        time.sleep(1)  # nie obciążamy serwera GPW
        if "excel" not in resp.headers.get("Content-Type", ""):
            # Dzień bez sesji: GPW zwraca zwykłą stronę HTML.
            no_session_marker.touch()
            return None
        cache.write_bytes(resp.content)
    return pd.read_excel(cache, engine="xlrd")


def first_session_on_or_after(day: date, http: requests.Session) -> tuple[date, pd.DataFrame]:
    for offset in range(10):
        d = day + timedelta(days=offset)
        df = fetch_gpw_session(d, http)
        if df is not None:
            return d, df
    raise RuntimeError(f"Brak sesji w ciągu 10 dni od {day}")


def last_session_on_or_before(day: date, http: requests.Session) -> tuple[date, pd.DataFrame]:
    for offset in range(10):
        d = day - timedelta(days=offset)
        df = fetch_gpw_session(d, http)
        if df is not None:
            return d, df
    raise RuntimeError(f"Brak sesji w ciągu 10 dni przed {day}")


def sample_sessions() -> dict[date, pd.DataFrame]:
    GPW_DIR.mkdir(parents=True, exist_ok=True)
    start = date.fromisoformat(START_DATE)
    end = date.fromisoformat(END_DATE)
    http = requests.Session()
    http.headers.update(HEADERS)

    sessions: dict[date, pd.DataFrame] = {}
    month = date(start.year, start.month, 1)
    while month <= end:
        d, df = first_session_on_or_after(max(month, start), http)
        if d <= end:
            sessions[d] = df
            print(f"  sesja {d}: {len(df)} spółek")
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)

    d, df = last_session_on_or_before(end, http)
    sessions[d] = df
    print(f"  ostatnia sesja {d}: {len(df)} spółek")
    return sessions


# Spółki, których wyszukiwarka Yahoo nie znajduje po ISIN. Tickery sprawdzone ręcznie
# (nazwa spółki w Yahoo zgodna z GPW). Bez tickera w Yahoo zostają:
# PRIMAMODA, MANYDEV (dawniej DRAGOWSKI) i REGNON (dawniej PRONOX).
MANUAL_TICKERS = {
    "CZ0005112300": "CEZ.WA",  # CEZ
    "EE3100001751": "SFG.WA",  # Silvano Fashion Group
    "AT0000827209": "WXF.WA",  # Warimpex
    "PLPBG0000029": "PBG.WA",  # PBG
    "PLREDAN00019": "RDN.WA",  # Redan
    "FR0000060873": "MBW.WA",  # Marie Brizard Wine & Spirits (dawniej SOBIESKI)
    "LU0122624777": "OPG.WA",  # CPI FIM (dawniej Orco Group)
}


def map_isin_to_yahoo(isins: list[str]) -> dict[str, str | None]:
    session = yahoo_session()
    result: dict[str, str | None] = {}
    for i, isin in enumerate(isins, 1):
        if isin in MANUAL_TICKERS:
            result[isin] = MANUAL_TICKERS[isin]
            print(f"  [{i}/{len(isins)}] {isin} -> {result[isin]} (ręcznie)")
            continue
        quotes = yf.Search(isin, max_results=10, session=session).quotes
        wse = [q["symbol"] for q in quotes if q.get("symbol", "").endswith(".WA")]
        result[isin] = wse[0] if wse else None
        print(f"  [{i}/{len(isins)}] {isin} -> {result[isin]}")
        time.sleep(0.5)
    return result


def main() -> None:
    print("Pobieranie sesji z archiwum GPW...")
    sessions = sample_sessions()
    dates = sorted(sessions)

    present = [set(sessions[d]["ISIN"]) for d in dates]
    always = set.intersection(*present)
    first, last = sessions[dates[0]], sessions[dates[-1]]
    in_both_ends = set(first["ISIN"]) & set(last["ISIN"])
    print(
        f"\nSesji w próbce: {len(dates)} ({dates[0]} .. {dates[-1]})\n"
        f"Spółki obecne na początku i na końcu: {len(in_both_ends)}\n"
        f"Spółki obecne we wszystkich sesjach: {len(always)}"
    )
    for isin in sorted(in_both_ends - always):
        missing = [d for d, s in zip(dates, present) if isin not in s]
        name = last.loc[last["ISIN"] == isin, "Nazwa"].iloc[0]
        print(f"  odrzucona (przerwa w notowaniu): {name} {isin}, brak w {len(missing)} sesjach, "
              f"od {missing[0]} do {missing[-1]}")

    universe = (
        first.loc[first["ISIN"].isin(always), ["ISIN", "Nazwa"]]
        .rename(columns={"ISIN": "isin", "Nazwa": "name_start"})
        .merge(
            last.loc[last["ISIN"].isin(always), ["ISIN", "Nazwa"]].rename(
                columns={"ISIN": "isin", "Nazwa": "name_end"}
            ),
            on="isin",
        )
        .sort_values("name_end")
        .reset_index(drop=True)
    )

    print("\nMapowanie ISIN -> ticker Yahoo...")
    mapping = map_isin_to_yahoo(universe["isin"].tolist())
    universe["yahoo_ticker"] = universe["isin"].map(mapping)

    universe.to_csv(UNIVERSE_CSV, index=False)
    unmapped = universe[universe["yahoo_ticker"].isna()]
    print(f"\nZapisano {UNIVERSE_CSV} ({len(universe)} spółek, bez tickera Yahoo: {len(unmapped)})")
    if len(unmapped):
        print(unmapped.to_string(index=False))


if __name__ == "__main__":
    main()
