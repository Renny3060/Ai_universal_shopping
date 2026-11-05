"""Comparador lado a lado: qual das opções escolhidas vale mais a pena."""
from dataclasses import dataclass, field
from typing import Optional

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
    return f"{v:.2f} €"


def compare(items: list[RankedProduct]) -> Comparison:
    if len(items) < MIN_ITEMS:
        raise ValueError(f"Escolhe pelo menos {MIN_ITEMS} artigos para comparar.")
    if len(items) > MAX_ITEMS:
        raise ValueError(f"Máximo de {MAX_ITEMS} artigos por comparação.")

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
        notes.append("Há opções com portes desconhecidos: o total pode estar subestimado.")
    conditions = {i.product.condition for i in items}
    if len(conditions) > 1:
        notes.append("Estados diferentes (" + ", ".join(sorted(conditions)) + "): o preço não é diretamente comparável.")
    if any(i.warnings for i in items):
        notes.append("Algumas opções têm avisos; vê a coluna Avisos.")

    c, b = items[cheapest], items[best]
    c_name, b_name = (c.product.store or "").replace("_", " ").title(), (b.product.store or "").replace("_", " ").title()
    if cheapest == best:
        verdict = (f"{c_name} ganha nas duas frentes: é a mais barata ({_fmt_money(c.total_cost)}) "
                   f"e a de melhor valor (score {c.score:.0f}).")
    else:
        diff = b.total_cost - c.total_cost
        verdict = (f"Mais barata: {c_name} ({_fmt_money(c.total_cost)}). "
                   f"Melhor valor: {b_name} (score {b.score:.0f}), "
                   f"por mais {_fmt_money(diff)}.")
    return Comparison(rows=rows, cheapest=cheapest, best_score=best, verdict=verdict, notes=notes)
