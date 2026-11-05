"""Comparador lado a lado: qual das opções escolhidas vale mais a pena."""
from dataclasses import dataclass, field
from typing import Optional

from backend.i18n import money, t
from backend.schemas.ranking import RankedProduct

MIN_ITEMS = 2
MAX_ITEMS = 6


@dataclass
class Comparison:
    rows: list[dict]
    cheapest: int                    # índice em rows
    best_score: int
    verdict: str
    notes: list[str] = field(default_factory=list)


def _fmt_money(v: float) -> str:
    return money(v)


def compare(items: list[RankedProduct]) -> Comparison:
    if len(items) < MIN_ITEMS:
        raise ValueError(t("Escolhe pelo menos {n} artigos para comparar.", n=MIN_ITEMS))
    if len(items) > MAX_ITEMS:
        raise ValueError(t("Máximo de {n} artigos por comparação.", n=MAX_ITEMS))

    rows = [
        {
            "Loja": i.product.store,
            "Título": i.product.title,
            "Preço": i.product.price,
            "Portes": i.shipping,                 # None = desconhecido
            "Impostos": i.taxes,
            "Total": i.total_cost,
            "Score": i.score,
            "Estado": i.product.condition,
            "Envio de": i.ships_from or i.product.origin_country,
            "Entrega (dias)": i.delivery_days,
            "Garantia (meses)": i.warranty_months,
            "Risco vendedor": i.vendor_risk,
            "Vendedor": i.product.seller_name,
            "Avisos": "; ".join(i.warnings),
            "Link": i.product.url,
        }
        for i in items
    ]
    cheapest = min(range(len(items)), key=lambda k: items[k].total_cost)
    best = max(range(len(items)), key=lambda k: (items[k].score, -items[k].total_cost))

    notes: list[str] = []
    if any(i.shipping is None for i in items):
        notes.append(t("Há opções com portes desconhecidos: o total pode estar subestimado."))
    conditions = {i.product.condition for i in items}
    if len(conditions) > 1:
        notes.append(t("Estados diferentes ({estados}): o preço não é diretamente comparável.", estados=", ".join(sorted(conditions))))
    if any(i.warnings for i in items):
        notes.append(t("Algumas opções têm avisos; vê a coluna Avisos."))

    c, b = items[cheapest], items[best]
    c_name, b_name = (c.product.store or "").replace("_", " ").title(), (b.product.store or "").replace("_", " ").title()
    if cheapest == best:
        verdict = t("{loja} ganha nas duas frentes: é a mais barata ({preco}) e a de melhor valor (score {score}).",
                    loja=c_name, preco=_fmt_money(c.total_cost), score=f"{c.score:.0f}")
    else:
        diff = b.total_cost - c.total_cost
        verdict = t("Mais barata: {a} ({pa}). Melhor valor: {b} (score {s}), por mais {d}.",
                    a=c_name, pa=_fmt_money(c.total_cost), b=b_name, s=f"{b.score:.0f}", d=_fmt_money(diff))
    return Comparison(rows=rows, cheapest=cheapest, best_score=best, verdict=verdict, notes=notes)
