"""Prazo de entrega e origem do envio.

Prazo conhecido (do artigo ou 'delivery_days' em stores.py) > estimativa por rota. As estimativas
são grosseiras e marcadas como tal: servem para ordenar e filtrar, não para prometer datas."""
from dataclasses import dataclass
from typing import Optional

from backend.services.regions import country_region, in_eu

# Dias úteis (limite superior típico) por rota, quando a loja não diz nada.
DEFAULT_DAYS = {
    "domestic": 3,        # loja no mesmo país
    "eu": 7,              # outra loja da UE
    "us": 15,             # EUA -> Europa
    "world": 25,          # Ásia e resto
}


@dataclass(frozen=True)
class Delivery:
    days: Optional[int]
    estimated: bool
    ships_from: Optional[str]
    note: str


def estimate_delivery(
    store_cfg: dict,
    user_country: str = "PT",
    listed_days: Optional[int] = None,
    origin_country: Optional[str] = None,
) -> Delivery:
    store_country = (store_cfg.get("country") or "").upper() or None
    ships_from = (origin_country or store_country or "").upper() or None

    if listed_days is not None:
        return Delivery(listed_days, False, ships_from, "Prazo indicado pela loja.")

    configured = store_cfg.get("delivery_days")
    if configured is not None:
        return Delivery(int(configured), False, ships_from, "Prazo configurado para esta loja.")

    if not ships_from:
        return Delivery(None, True, None, "Origem do envio desconhecida: prazo não estimado.")

    user = (user_country or "PT").upper()
    if ships_from == user:
        kind = "domestic"
    elif in_eu(ships_from) and in_eu(user):
        kind = "eu"
    elif country_region(ships_from) == "US":
        kind = "us"
    else:
        kind = "world"
    days = DEFAULT_DAYS[kind]
    return Delivery(days, True, ships_from, f"Estimativa por rota ({ships_from} → {user}): até {days} dias.")
