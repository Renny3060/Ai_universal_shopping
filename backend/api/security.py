from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.agents.group2_search.stores import STORES
from backend.schemas.ranking import RankedProduct
from backend.services.site_security import SiteCheck, check_site, pre_order_checklist

router = APIRouter(prefix="/security", tags=["segurança"])


class CheckIn(BaseModel):
    url: str = Field(max_length=2048)
    store: Optional[str] = Field(None, max_length=100)
    live: bool = True


class PreOrderIn(BaseModel):
    item: RankedProduct
    live: bool = True


def _out(c: SiteCheck) -> dict:
    return {"level": c.level, "ok": c.ok, "problems": c.problems, "warnings": c.warnings,
            "checks_done": c.checks_done, "final_url": c.final_url}


@router.post("/check")
def check(body: CheckIn) -> dict:
    """Verifica um link antes de o abrir. O endereço nunca é aberto se for interno/privado."""
    return _out(check_site(body.url, STORES.get(body.store or ""), live=body.live))


@router.post("/pre-order")
def pre_order(body: PreOrderIn) -> dict:
    """Lista de verificação final antes de encomendar."""
    cfg = STORES.get(body.item.product.store)
    return _out(pre_order_checklist(body.item, cfg, live=body.live))
