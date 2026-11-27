from typing import Optional

from fastapi import APIRouter, Query

from backend.agents.group2_search.stores import STORES
from backend.services import store_health
from backend.services.regions import REGION_LABELS, store_region

router = APIRouter(prefix="/stores", tags=["lojas"])


@router.get("")
def list_stores(region: Optional[str] = Query(None, description="PT, EU, US ou WORLD"),
                vertical: Optional[str] = None) -> dict:
    rows = []
    for name, cfg in STORES.items():
        reg = store_region(cfg)
        if region and reg != region.upper() and not (region.upper() == "EU" and reg == "PT"):
            continue
        if vertical and vertical not in cfg.get("verticals", []):
            continue
        rows.append({
            "name": name,
            "country": cfg.get("country"),
            "region": reg,
            "verticals": cfg.get("verticals", []),
            "base_url": cfg.get("base_url"),
            "disabled": store_health.is_disabled(name),
        })
    return {"total": len(rows), "regions": REGION_LABELS, "stores": rows}


# ---------- sondar / registar / estado do catálogo ----------
import json as _json
from collections import Counter as _Counter

from fastapi import HTTPException
from pydantic import BaseModel, Field

from backend.agents.group2_search.probe import ACTIVE, probe_site
from backend.config import DATA_DIR
from backend.services.limits import search_slot
from backend.services.site_security import check_site
from backend.services.store_registry import add_store, remove_store


class ProbeIn(BaseModel):
    url: str = Field(max_length=2048)
    name: str = Field("", max_length=60)
    country: str = Field("PT", max_length=2)
    category: str = Field("Eletrónica", max_length=40)
    term: str | None = Field(None, max_length=100)
    save: bool = False            # True = se funcionar, fica disponível nas pesquisas


@router.post("/probe")
def probe(body: ProbeIn) -> dict:
    """Testa se uma loja nova consegue ser pesquisada. Só HTTP (o servidor faz o pedido: cada pedido, incluindo
    redirecionamentos, é validado contra endereços internos)."""
    url = body.url.strip()
    url = url if "://" in url else f"https://{url}"
    pre = check_site(url, None, live=False)
    if not pre.ok:
        raise HTTPException(status_code=422, detail="URL recusado: " + "; ".join(pre.problems))
    name = body.name.strip() or (url.split("//", 1)[1].split("/", 1)[0].removeprefix("www.").split(".")[0])
    with search_slot() as got:                    # abre páginas de um site à escolha de quem chama: conta como uma pesquisa
        if not got:
            raise HTTPException(status_code=503, detail="Servidor ocupado com outras pesquisas. Tenta de novo daqui a instantes.")
        res = probe_site(name, url, body.country, body.category, body.term)
    out = {"state": res.state, "mode": res.mode, "how": res.how, "n_products": res.n_products,
           "search_url": res.template, "detail": res.detail, "registered_as": None}
    if body.save and res.state == ACTIVE:
        out["registered_as"] = add_store(name, res.cfg)
    return out


@router.delete("/{key}", status_code=204)
def unregister(key: str) -> None:
    """Remove uma loja sondada. As lojas escritas à mão (stores.py) não se removem por aqui."""
    if not remove_store(key):
        raise HTTPException(status_code=404, detail="Loja sondada não encontrada.")


@router.get("/catalog/status")
def catalog_status() -> dict:
    """Resumo do que o sondador já testou (data/catalog_status.json)."""
    try:
        data = _json.loads((DATA_DIR / "catalog_status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    by_state = _Counter(v.get("state") for v in data.values())
    return {"tested": len(data), "by_state": dict(by_state), "active_in_registry": len(STORES)}
