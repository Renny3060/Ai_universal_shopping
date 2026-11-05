"""Pilar 3: garantia. Usa o valor da loja se existir; senão estima o MÍNIMO LEGAL e marca-o como estimativa.

Regras usadas (resumo, não é aconselhamento jurídico):
- Bens novos vendidos por profissional na UE: 2 anos (diretiva); Portugal: 3 anos (DL 84/2021).
- Bens usados/recondicionados vendidos por profissional: Portugal 18 meses; resto da UE 12 meses
  (mínimo que as partes podem acordar).
- Fora da UE (EUA, Ásia...): a garantia da UE não se aplica; fica desconhecida, a confirmar na loja.
- Anúncios de particulares: sem garantia legal de consumo.
"""
from dataclasses import dataclass
from typing import Optional

from backend.services.regions import in_eu


@dataclass(frozen=True)
class Warranty:
    months: Optional[int]        # None = desconhecida
    estimated: bool
    note: str


def estimate_warranty(
    condition: str,
    store_cfg: dict,
    listed_months: Optional[int] = None,
    ships_from: Optional[str] = None,
) -> Warranty:
    if listed_months is not None:
        return Warranty(listed_months, False, "Garantia indicada pela loja.")
    if store_cfg.get("private_listings"):
        return Warranty(0, True, "Anúncio de particular: sem garantia legal de consumo.")

    country = (store_cfg.get("country") or ships_from or "").upper()
    if not in_eu(country):
        return Warranty(None, True, "Loja fora da UE: a garantia legal da UE pode não se aplicar; confirmar na loja.")

    if condition == "new":
        months = 36 if country == "PT" else 24
    else:
        months = 18 if country == "PT" else 12
    return Warranty(months, True, f"Mínimo legal estimado ({months} meses); confirmar na loja.")
