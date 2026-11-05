"""Pilar 4: reputação do vendedor. Devolve um risco simples (low / medium / high) com a razão.

Só usa o que a loja dá: avaliação do vendedor (se existir), se o vendedor é a própria loja e se o
anúncio é de particular. Sem dados, o risco é 'unknown' (nunca se inventa reputação)."""
from dataclasses import dataclass
from typing import Optional

from backend.agents.group3_logic.sellers import is_external_seller

LOW, MEDIUM, HIGH, UNKNOWN = "low", "medium", "high", "unknown"

RISK_LABELS = {LOW: "Baixo", MEDIUM: "Médio", HIGH: "Alto", UNKNOWN: "Desconhecido"}


@dataclass(frozen=True)
class VendorAssessment:
    risk: str
    reason: str


def normalize_rating(rating: Optional[float]) -> Optional[float]:
    """Põe a avaliação na escala 0-5. Aceita 0-5, 0-10 (se > 5) ou percentagem (se > 10)."""
    if rating is None or rating < 0:
        return None
    if rating <= 5:
        return float(rating)
    if rating <= 10:
        return rating / 2
    if rating <= 100:
        return rating / 20
    return None


def assess_vendor(store: str, seller_name: Optional[str], seller_rating: Optional[float],
                  store_cfg: dict) -> VendorAssessment:
    if store_cfg.get("private_listings"):
        return VendorAssessment(MEDIUM, "Particular: sem garantia nem devolução asseguradas.")

    stars = normalize_rating(seller_rating)
    if stars is not None:
        if stars < 3.5:
            return VendorAssessment(HIGH, f"Avaliação do vendedor baixa ({stars:.1f}/5).")
        if stars < 4.2:
            return VendorAssessment(MEDIUM, f"Avaliação do vendedor mediana ({stars:.1f}/5).")
        return VendorAssessment(LOW, f"Avaliação do vendedor boa ({stars:.1f}/5).")

    external = is_external_seller(store, seller_name, {store: store_cfg})
    if external:
        return VendorAssessment(MEDIUM, f"Vendedor externo ({seller_name}) sem reputação conhecida.")
    if seller_name and store_cfg.get("own_seller_names"):
        return VendorAssessment(LOW, "Vendido pela própria loja.")
    return VendorAssessment(UNKNOWN, "Sem dados do vendedor.")
