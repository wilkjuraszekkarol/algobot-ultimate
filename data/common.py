"""Wspólne ustawienia i narzędzia dla skryptów pobierających dane."""

import os
import shutil
import tempfile
from pathlib import Path

import certifi
from curl_cffi import requests as curl_requests

DATA_DIR = Path(__file__).resolve().parent
RAW_DIR = DATA_DIR / "raw"

START_DATE = "2010-01-01"
END_DATE = "2026-11-30"  # włącznie

UNIVERSE_CSV = DATA_DIR / "universe.csv"
HISTORY_CSV = DATA_DIR / "gpw_daily_2010_2026.csv"
REPORT_CSV = DATA_DIR / "continuity_report.csv"


def yahoo_session() -> curl_requests.Session:
    """Sesja HTTP dla yfinance.

    curl_cffi (używany przez yfinance) nie radzi sobie z nie-ASCII znakami
    w ścieżce do pliku certyfikatów (np. "najróżniejsze" w ścieżce projektu).
    Kopiujemy więc plik certyfikatów do katalogu tymczasowego o ścieżce ASCII.
    """
    ca_path = os.path.join(tempfile.gettempdir(), "yf_cacert.pem")
    if not ca_path.isascii():
        raise RuntimeError(f"Ścieżka katalogu tymczasowego nie jest ASCII: {ca_path}")
    shutil.copy(certifi.where(), ca_path)
    return curl_requests.Session(impersonate="chrome", verify=ca_path)
