from typing import Optional

from backend.agents.group3_logic.relevance_score import LOW_COVERAGE_WARNING, MARKER_WARNING
from backend.agents.group3_logic.relevance_score import penalty as relevance_penalty
from backend.schemas.ranking import RankedProduct

CONDITION_FACTOR = {"new": 1.0, "refurbished": 0.75, "used": 0.3}
W_PRICE, W_CONDITION = 0.8, 0.2
HIGH_RISK_VENDOR_PENALTY = 20.0   # pontos retirados a vendedores de risco alto (Pilar 4)

# Aviso do validador quando há categoria pedida mas o título não permite confirmá-la (o LLM não teve
# tempo e as regras não o reconhecem). Estes itens passam sempre DEPOIS dos confirmados, qualquer
# que seja a ordenação: são mais prováveis de ser artigos de outra categoria (ex.: uma caixa de PC
# numa pesquisa de portáteis).
UNCONFIRMED_WARNING = "Categoria não identificada pelo título."

# Itens de lojas de livros quando o pedido não é sobre livros: também passam depois dos restantes.
BOOK_WARNING = "Livro (loja de livros): pode não ser o produto pedido."


def _unconfirmed(item: RankedProduct) -> bool:
    # Também passam depois: artigos pouco relevantes para o pedido (livros, merchandising, título sem as palavras pedidas).
    return any(w in item.warnings for w in (UNCONFIRMED_WARNING, BOOK_WARNING, LOW_COVERAGE_WARNING, MARKER_WARNING))


def rank(items: list[RankedProduct], sort: str = "best_value",
         penalties: Optional[dict[str, float]] = None, wanted_text: str = "") -> list[RankedProduct]:
    """sort: 'best_value' (pontuação) ou 'cheapest' (menor custo total).
    A pontuação é relativa aos resultados desta pesquisa (0 a 100).
    penalties: pontos a retirar à pontuação por loja (só em best_value); 'cheapest' ignora-as."""
    if not items:
        return items

    costs = [i.total_cost for i in items]
    lo, hi = min(costs), max(costs)
    for i in items:
        price_score = 1 - (i.total_cost - lo) / max(hi - lo, 0.2 * lo, 0.01)
        cond = CONDITION_FACTOR.get(i.product.condition, 0.8)
        i.score = round(100 * (W_PRICE * price_score + W_CONDITION * cond), 1)
        if getattr(i, "vendor_risk", None) == "high":
            i.score = round(max(0.0, i.score - HIGH_RISK_VENDOR_PENALTY), 1)
        if sort != "cheapest" and penalties:
            i.score = round(max(0.0, i.score - penalties.get(i.product.store, 0.0)), 1)
        pts, notes = relevance_penalty(i.product.title, wanted_text) if wanted_text else (0.0, [])
        for note in notes:                                   # o aviso aparece sempre; a perda de pontos só no "melhor valor"
            if note not in i.warnings:
                i.warnings.append(note)
        if sort != "cheapest" and pts:
            i.score = round(max(0.0, i.score - pts), 1)

    if sort == "cheapest":
        return sorted(items, key=lambda i: (_unconfirmed(i), i.total_cost))
    return sorted(items, key=lambda i: (_unconfirmed(i), -i.score))