"""O preço de hoje é bom? Compara o preço atual de um artigo com o que já registámos dele (histórico local).

O histórico só existe para artigos que já apareceram em pesquisas anteriores neste computador: com poucos registos
não se afirma nada (nunca se inventa um "bom negócio")."""
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import PriceHistory, Product

MIN_POINTS = 3              # menos registos que isto: não há contexto fiável
BELOW_AVG_PCT = 7.0         # só se destaca quando está pelo menos 7% abaixo da média
ABOVE_AVG_PCT = 10.0


@dataclass(frozen=True)
class PriceContext:
    points: int
    lowest: float
    highest: float
    average: float
    verdict: str            # 'lowest' | 'below_avg' | 'above_avg' | 'normal' | 'unknown'
    pct_vs_avg: Optional[float]     # negativo = abaixo da média

    @property
    def label(self) -> Optional[str]:
        if self.verdict == "lowest":
            return "Mais baixo que registámos"
        if self.verdict == "below_avg" and self.pct_vs_avg is not None:
            return f"{abs(self.pct_vs_avg):.0f}% abaixo da média"
        if self.verdict == "above_avg" and self.pct_vs_avg is not None:
            return f"{self.pct_vs_avg:.0f}% acima da média"
        return None


def summarize(prices: list[float], current: float) -> PriceContext:
    """`prices` = histórico registado (inclui o preço atual, se já foi gravado)."""
    clean = [p for p in prices if p and p > 0]
    if len(clean) < MIN_POINTS or current <= 0:
        return PriceContext(len(clean), min(clean, default=0.0), max(clean, default=0.0),
                            sum(clean) / len(clean) if clean else 0.0, "unknown", None)
    avg = sum(clean) / len(clean)
    pct = (current - avg) / avg * 100
    others = [p for p in clean if abs(p - current) > 1e-9]
    if others and current <= min(clean) + 1e-9 and current < min(others):
        verdict = "lowest"
    elif pct <= -BELOW_AVG_PCT:
        verdict = "below_avg"
    elif pct >= ABOVE_AVG_PCT:
        verdict = "above_avg"
    else:
        verdict = "normal"
    return PriceContext(len(clean), min(clean), max(clean), avg, verdict, round(pct, 1))


def contexts_for(db: Session, items: list[tuple[str, str, float]]) -> dict[tuple[str, str], PriceContext]:
    """items: [(loja, external_id, preço atual)]. Devolve o contexto de cada um que tenha histórico."""
    if not items:
        return {}
    wanted = {(s, e): cur for s, e, cur in items}
    stores = {s for s, _ in wanted}
    ids = {e for _, e in wanted}
    rows = db.execute(
        select(Product.store, Product.external_id, PriceHistory.price)
        .join(PriceHistory, PriceHistory.product_id == Product.id)
        .where(Product.store.in_(stores), Product.external_id.in_(ids))
    ).all()
    history: dict[tuple[str, str], list[float]] = {}
    for store, ext, price in rows:
        if (store, ext) in wanted:
            history.setdefault((store, ext), []).append(price)
    return {k: summarize(v, wanted[k]) for k, v in history.items()}
