"""Fluxo completo de pesquisa (Grupos 1 a 3) num único ponto, usado pela API.

A interface Streamlit tem o mesmo fluxo inline; quando houver tempo, passa a usar esta função."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

from backend.agents.group1_input.pipeline import LAST_RUN as G1_RUN, run_group1
from backend.agents.group1_input.request_parser import finalize_request, parse_request
from backend.agents.group2_search.aggregator import search_all
from backend.agents.group3_logic.categories import category_hint, infer_wanted_category
from backend.agents.group3_logic.category_llm import classify_titles
from backend.agents.group3_logic.pipeline import run_group3
from backend.agents.group3_logic.vertical_rules import detect_vertical
from backend.schemas.ranking import RankedProduct, RejectedProduct
from backend.utils.query_cleaning import clean_search_term


@dataclass
class SearchOutcome:
    term: str
    wanted_category: Optional[str]
    vertical: Optional[str]
    max_budget: Optional[float]
    ranked: list[RankedProduct]
    rejected: list[RejectedProduct]
    errors: dict[str, str]
    llm_failed: bool


def run_search(
    text: str,
    user_country: str = "PT",
    excluded: Optional[list[str]] = None,
    regions: Optional[list[str]] = None,
    vertical: Optional[str] = "auto",       # "auto" = detetar; None = todas as lojas; ou "tech", "moto"...
    use_cache: bool = True,
    sort: str = "best_value",
) -> SearchOutcome:
    if not text or not text.strip():
        raise ValueError("O pedido está vazio.")

    with ThreadPoolExecutor(max_workers=1) as pool:
        g1_future = pool.submit(run_group1, text)          # LLM em paralelo com o scraping
        req = parse_request(text)
        term = req.term
        eq = None
        if req.needs_llm_term:
            eq = g1_future.result()
            term = clean_search_term(" ".join(eq.query.keywords[:3])) or term
        hint = category_hint(term, text)
        chosen_vertical = detect_vertical(text) if vertical == "auto" else vertical
        results, errors = search_all(term, excluded=excluded, use_cache=use_cache, hint=hint,
                                     vertical=chosen_vertical, regions=regions, home_country=user_country)
        eq = eq or g1_future.result()
        req, specs = finalize_request(req, eq)

    if infer_wanted_category(term):
        titles = [r.title for r in sorted(results, key=lambda r: r.price)
                  if not (req.max_budget and r.price > req.max_budget)]
        classify_titles(titles)

    ranked, rejected, wanted = run_group3(
        results, wanted_text=term, max_budget=req.max_budget, specs=specs, sort=sort,
        vertical=chosen_vertical, request=req, user_country=user_country,
    )
    return SearchOutcome(
        term=term, wanted_category=wanted, vertical=chosen_vertical, max_budget=req.max_budget,
        ranked=ranked, rejected=rejected, errors=errors, llm_failed=G1_RUN["llm_failed"],
    )
