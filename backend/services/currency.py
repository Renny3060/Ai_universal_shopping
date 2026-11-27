"""Conversão para EUR (para comparar lojas dos EUA, Reino Unido, Ásia... com as europeias).

Taxas: referência diária do BCE (gratuita, sem chave), guardada em data/fx_rates.json e renovada ao fim de
24 h. Sem rede, usa a última guardada; sem ficheiro nenhum, usa taxas fixas aproximadas (FALLBACK_RATES,
de referência, podem estar desatualizadas e o resultado fica marcado como tal).
Moeda desconhecida -> None: o artigo NÃO deve entrar no ranking (um preço em moeda errada é pior que nenhum)."""
import json
import re
import threading
import time
from pathlib import Path
from typing import Optional

import httpx

from backend.config import DATA_DIR
from backend.services.atomic_io import write_text_atomic

FILE = DATA_DIR / "fx_rates.json"
ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
MAX_AGE_S = 24 * 3600
RETRY_AFTER_FAIL_S = 600       # depois de uma falha do BCE não se volta a tentar logo (cada tentativa bloqueia até 6 s)

# Unidades de moeda estrangeira por 1 EUR. Só para quando não há taxas do BCE.
FALLBACK_RATES = {
    "EUR": 1.0, "USD": 1.08, "GBP": 0.85, "CAD": 1.47, "AUD": 1.65, "NZD": 1.80, "JPY": 163.0,
    "CNY": 7.8, "HKD": 8.4, "SGD": 1.45, "KRW": 1460.0, "INR": 90.0, "CHF": 0.95, "SEK": 11.5,
    "NOK": 11.6, "DKK": 7.46, "PLN": 4.3, "CZK": 25.0, "HUF": 395.0, "RON": 4.97, "BGN": 1.96,
    "TRY": 35.0, "BRL": 5.9, "MXN": 19.5, "ZAR": 20.0, "ILS": 4.0, "THB": 38.0, "IDR": 17000.0,
    "MYR": 4.9, "PHP": 62.0,
}

# País da loja -> moeda mais provável quando a página não a diz.
COUNTRY_CURRENCY = {
    "US": "USD", "GB": "GBP", "UK": "GBP", "CA": "CAD", "AU": "AUD", "NZ": "NZD", "JP": "JPY",
    "CN": "CNY", "HK": "HKD", "SG": "SGD", "KR": "KRW", "IN": "INR", "CH": "CHF", "SE": "SEK",
    "NO": "NOK", "DK": "DKK", "PL": "PLN", "CZ": "CZK", "HU": "HUF", "RO": "RON", "BG": "BGN",
    "TR": "TRY", "BR": "BRL", "MX": "MXN", "ZA": "ZAR", "IL": "ILS", "TH": "THB", "ID": "IDR",
    "MY": "MYR", "PH": "PHP",
}
# Sem entrada (ex.: AE, que usa AED e o BCE não publica): a moeda assume-se EUR no mapa, por isso
# currency_for_country devolve "EUR" e o chamador deve exigir moeda explícita nestes casos.

_mem: Optional[dict] = None
_last_fail: float = float("-inf")
_refresh_lock = threading.Lock()


def _read(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data.get("rates"), dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def parse_ecb(xml: str) -> dict[str, float]:
    """<Cube currency='USD' rate='1.0842'/> -> {'USD': 1.0842, ..., 'EUR': 1.0}"""
    rates = {m.group(1): float(m.group(2)) for m in re.finditer(r"currency=['\"]([A-Z]{3})['\"]\s+rate=['\"]([\d.]+)['\"]", xml)}
    if rates:
        rates["EUR"] = 1.0
    return rates


def refresh(path: Optional[Path] = None, now: Optional[float] = None) -> bool:
    """Descarrega as taxas do BCE. True se atualizou; False se falhou (as antigas ficam)."""
    global _mem, _last_fail
    path = path or FILE
    try:
        resp = httpx.get(ECB_URL, timeout=6.0, follow_redirects=True)
        resp.raise_for_status()
        rates = parse_ecb(resp.text)
    except (httpx.HTTPError, ValueError):
        _last_fail = time.monotonic()
        return False
    if len(rates) < 10:
        _last_fail = time.monotonic()
        return False
    data = {"fetched_at": time.time() if now is None else now, "source": "ECB", "rates": rates}
    try:
        write_text_atomic(path, json.dumps(data))
    except OSError:
        pass
    if path == FILE:
        _mem = data
    return True


def get_rates(path: Optional[Path] = None, now: Optional[float] = None, allow_refresh: bool = True) -> dict:
    """{'rates': {...}, 'source': 'ECB'|'ECB (antigas)'|'aproximadas', 'fetched_at': ts|None}"""
    global _mem
    path = path or FILE
    now = time.time() if now is None else now
    data = _mem if (path == FILE and _mem is not None) else _read(path)
    if path == FILE and data is not None:
        _mem = data
    fresh = data is not None and now - data.get("fetched_at", 0) < MAX_AGE_S
    if not fresh and allow_refresh and time.monotonic() - _last_fail >= RETRY_AFTER_FAIL_S:
        with _refresh_lock:                                  # várias threads com taxas velhas: só uma vai à rede
            if path == FILE and _mem is not None and now - _mem.get("fetched_at", 0) < MAX_AGE_S:
                data, fresh = _mem, True                     # outra thread já renovou enquanto esperávamos
            elif time.monotonic() - _last_fail >= RETRY_AFTER_FAIL_S and refresh(path, now):
                data = _mem if path == FILE else _read(path)
                fresh = True
    if data is None:
        return {"rates": dict(FALLBACK_RATES), "source": "aproximadas", "fetched_at": None}
    return {"rates": {**FALLBACK_RATES, **data["rates"]}, "source": "ECB" if fresh else "ECB (antigas)",
            "fetched_at": data.get("fetched_at")}


def to_eur(amount: float, currency: Optional[str], rates: Optional[dict] = None) -> Optional[tuple[float, float]]:
    """(valor em EUR, taxa usada) ou None se a moeda é desconhecida. Sem moeda indicada assume EUR."""
    cur = (currency or "EUR").strip().upper()
    table = (rates or get_rates())["rates"]
    rate = table.get(cur)
    if not rate or rate <= 0:
        return None
    return round(amount / rate, 2), rate


def currency_for_country(country: Optional[str]) -> str:
    return COUNTRY_CURRENCY.get((country or "").upper(), "EUR")
