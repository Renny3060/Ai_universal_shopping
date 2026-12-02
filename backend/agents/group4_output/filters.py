"""Agente 19: filtros dinâmicos e ordenação sobre resultados já validados (Grupo 3).

Funciona só sobre a lista em memória: mudar um filtro nunca volta a pesquisar nas lojas.
"""
from dataclasses import dataclass, field
from typing import Optional

from backend.agents.group3_logic.sellers import is_external_seller
from backend.schemas.ranking import RankedProduct

SORT_OPTIONS: dict[str, str] = {
    "best_value": "Melhor valor",
    "cheapest": "Menor custo total",
    "price_desc": "Maior custo total",
    "store": "Loja (A-Z)",
    "title": "Título (A-Z)",
}


@dataclass
class FilterSpec:
    min_total: Optional[float] = None
    max_total: Optional[float] = None
    stores: list[str] = field(default_factory=list)          # vazio = todas
    conditions: list[str] = field(default_factory=list)      # vazio = todos
    countries: list[str] = field(default_factory=list)       # vazio = todos; origem desconhecida passa
    only_own_seller: bool = False
    only_known_shipping: bool = False
    min_score: float = 0.0
    max_delivery_days: Optional[int] = None     # itens sem prazo conhecido ficam de fora
    min_warranty_months: Optional[int] = None   # itens com garantia desconhecida ficam de fora
    exclude_high_risk_vendors: bool = False
    hide_out_of_stock: bool = False                          # por defeito os esgotados aparecem (há lojas com aviso de reposição)
    regions: list[str] = field(default_factory=list)   # PT / EU / US / WORLD; vazio = todas
    text: str = ""                                           # palavras que têm de estar no título


def _expand_regions(regions: list[str]) -> set[str]:
    wanted = {r.upper() for r in regions}
    if "EU" in wanted:
        wanted.add("PT")      # PT faz parte da UE
    return wanted


def _matches(item: RankedProduct, spec: FilterSpec) -> bool:
    p = item.product
    if spec.min_total is not None and item.total_cost < spec.min_total:
        return False
    if spec.max_total is not None and item.total_cost > spec.max_total:
        return False
    if spec.stores and p.store not in spec.stores:
        return False
    if spec.conditions and p.condition not in spec.conditions:
        return False
    if spec.countries and p.origin_country and p.origin_country.upper() not in {c.upper() for c in spec.countries}:
        return False
    if spec.only_own_seller and is_external_seller(p.store, p.seller_name):
        return False
    if spec.only_known_shipping and item.shipping is None:
        return False
    if item.score < spec.min_score:
        return False
    if spec.max_delivery_days is not None and (item.delivery_days is None or item.delivery_days > spec.max_delivery_days):
        return False
    if spec.min_warranty_months is not None and (item.warranty_months is None or item.warranty_months < spec.min_warranty_months):
        return False
    if spec.exclude_high_risk_vendors and item.vendor_risk == "high":
        return False
    if spec.hide_out_of_stock and not p.in_stock:
        return False
    if spec.regions and item.store_region and item.store_region not in _expand_regions(spec.regions):
        return False
    title = p.title.lower()
    if any(word not in title for word in spec.text.lower().split()):
        return False
    return True


def apply_filters(items: list[RankedProduct], spec: FilterSpec) -> list[RankedProduct]:
    return [i for i in items if _matches(i, spec)]


def sort_items(items: list[RankedProduct], key: str = "best_value") -> list[RankedProduct]:
    """Ordenação estável; chave desconhecida levanta ValueError (evita falhas silenciosas)."""
    sold_out = lambda i: not i.product.in_stock          # noqa: E731 - esgotados no fim, mas visíveis
    if key == "best_value":
        return sorted(items, key=lambda i: (sold_out(i), -i.score, i.total_cost))
    if key == "cheapest":
        return sorted(items, key=lambda i: (sold_out(i), i.total_cost, -i.score))
    if key == "price_desc":
        return sorted(items, key=lambda i: (sold_out(i), -i.total_cost, -i.score))
    if key == "store":
        return sorted(items, key=lambda i: (i.product.store, i.total_cost))
    if key == "title":
        return sorted(items, key=lambda i: (i.product.title.lower(), i.total_cost))
    raise ValueError(f"Ordenação desconhecida: {key}")


def available_options(items: list[RankedProduct]) -> dict:
    """Valores reais presentes nos resultados, para montar os controlos da interface."""
    totals = [i.total_cost for i in items]
    return {
        "stores": sorted({i.product.store for i in items}),
        "conditions": sorted({i.product.condition for i in items}),
        "regions": sorted({i.store_region for i in items if i.store_region}),
        "countries": sorted({i.product.origin_country.upper() for i in items if i.product.origin_country}),
        "min_total": min(totals) if totals else 0.0,
        "max_total": max(totals) if totals else 0.0,
    }
