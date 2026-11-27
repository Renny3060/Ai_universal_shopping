from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.agents.group4_output.compare import MAX_ITEMS, MIN_ITEMS, compare
from backend.agents.group4_output.filters import (
    SORT_OPTIONS, FilterSpec, apply_filters, available_options, sort_items,
)
from backend.agents.group4_output.ui_formatter import rejected_rows, to_rows
from backend.config import settings
from backend.db.database import get_db
from backend.services.limits import search_slot
from backend.schemas.ranking import RankedProduct
from backend.services.profile import get_profile
from backend.services.search_service import run_search

MAX_REFINE_ITEMS = 100

router = APIRouter(tags=["pesquisa"])


class FilterIn(BaseModel):
    min_total: Optional[float] = None
    max_total: Optional[float] = None
    stores: list[str] = Field(default_factory=list, max_length=200)
    conditions: list[str] = Field(default_factory=list, max_length=20)
    countries: list[str] = Field(default_factory=list, max_length=100)
    regions: list[str] = Field(default_factory=list, max_length=20)
    only_own_seller: bool = False
    only_known_shipping: bool = False
    exclude_high_risk_vendors: bool = False
    min_score: float = 0.0
    max_delivery_days: Optional[int] = None
    min_warranty_months: Optional[int] = None
    text: str = Field("", max_length=200)

    def to_spec(self) -> FilterSpec:
        return FilterSpec(**self.model_dump())


class SearchIn(BaseModel):
    text: str = Field(min_length=1, max_length=settings.max_query_chars, description="Pedido em linguagem natural.")
    sort: str = "best_value"
    vertical: Optional[str] = "auto"
    use_cache: bool = True
    regions: Optional[list[str]] = Field(None, max_length=20)        # None = usar as do perfil
    filters: FilterIn = Field(default_factory=FilterIn)


@router.get("/sort-options")
def sort_options() -> dict:
    return SORT_OPTIONS


@router.post("/search")
def search(body: SearchIn, db: Session = Depends(get_db)) -> dict:
    if body.sort not in SORT_OPTIONS:
        raise HTTPException(status_code=422, detail=f"Ordenação inválida. Opções: {', '.join(SORT_OPTIONS)}.")
    profile = get_profile(db)
    db.commit()
    regions = body.regions if body.regions is not None else profile.prefs.regions
    try:
        with search_slot() as got:
            if not got:
                raise HTTPException(status_code=503, detail="Servidor ocupado com outras pesquisas. Tenta de novo daqui a instantes.")
            out = run_search(
                body.text, user_country=profile.country, excluded=profile.excluded_stores,
                regions=regions, vertical=body.vertical, use_cache=body.use_cache,
                sort="cheapest" if body.sort == "cheapest" else "best_value",
            )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    items = apply_filters(out.ranked, body.filters.to_spec())
    items = sort_items(items, body.sort)
    return {
        "term": out.term,
        "category": out.wanted_category,
        "vertical": out.vertical,
        "max_budget": out.max_budget,
        "llm_failed": out.llm_failed,
        "total_before_filters": len(out.ranked),
        "options": available_options(out.ranked),
        "results": [i.model_dump() for i in items],
        "rows": to_rows(items),
        "rejected": rejected_rows(out.rejected),
        "errors": out.errors,
    }


class CompareIn(BaseModel):
    items: list[RankedProduct] = Field(max_length=MAX_ITEMS)      # sem limite, um pedido enorme gastava memória e CPU


@router.post("/compare")
def compare_items(body: CompareIn) -> dict:
    try:
        c = compare(body.items)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"{e} (entre {MIN_ITEMS} e {MAX_ITEMS})") from e
    return {"rows": c.rows, "cheapest": c.cheapest, "best_score": c.best_score,
            "verdict": c.verdict, "notes": c.notes}


class RefineIn(BaseModel):
    items: list[RankedProduct] = Field(max_length=MAX_REFINE_ITEMS)
    top: int = Field(10, ge=1, le=30)


@router.post("/refine")
def refine(body: RefineIn) -> dict:
    """Stock em tempo real, portes e prazo reais dos `top` primeiros (abre a página de cada produto)."""
    from backend.agents.group2_search.stores import STORES
    from backend.agents.group3_logic.refine import refine_top
    with search_slot() as got:
        if not got:
            raise HTTPException(status_code=503, detail="Servidor ocupado com outras pesquisas. Tenta de novo daqui a instantes.")
        items, errors = refine_top(body.items, STORES, top=body.top)
    return {"results": [i.model_dump() for i in items], "rows": to_rows(items), "errors": errors}
