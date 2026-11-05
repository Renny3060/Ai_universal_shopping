"""Regiões de lojas: PT, EU (resto da UE), US e WORLD (tudo o resto).

Usadas para escolher onde pesquisar (perfil), estimar prazos e saber se a garantia da UE se aplica."""
from typing import Optional

EU_COUNTRIES = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT",
    "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE",
})

REGION_LABELS = {"PT": "Portugal", "EU": "União Europeia", "US": "Estados Unidos", "WORLD": "Resto do mundo"}


def country_region(country: Optional[str]) -> str:
    """Região de um país: PT, EU (UE sem PT), US ou WORLD. Sem país, WORLD (não se assume nada)."""
    c = (country or "").strip().upper()
    if c == "PT":
        return "PT"
    if c in EU_COUNTRIES:
        return "EU"
    if c == "US":
        return "US"
    return "WORLD"


def store_region(cfg: dict) -> str:
    """Região da loja. 'region_group' em stores.py manda; senão vem do país da loja."""
    forced = str(cfg.get("region_group", "")).upper()
    if forced in REGION_LABELS:
        return forced
    return country_region(cfg.get("country"))


def in_eu(country: Optional[str]) -> bool:
    return (country or "").strip().upper() in EU_COUNTRIES


def stores_in_regions(stores: dict, regions: list[str]) -> list[str]:
    """Nomes das lojas das regiões pedidas. 'EU' inclui PT (PT é UE); lista vazia = todas."""
    if not regions:
        return list(stores)
    wanted = {r.upper() for r in regions}
    if "EU" in wanted:
        wanted.add("PT")
    return [n for n, cfg in stores.items() if store_region(cfg) in wanted]
