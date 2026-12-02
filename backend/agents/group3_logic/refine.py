"""Refinamento dos melhores resultados: stock em tempo real, portes e prazo reais.

A listagem de uma loja raramente traz portes nem confirma stock. Abre-se a página de cada um dos N primeiros
(em paralelo, HTTP primeiro) e corrige-se o que a página afirma de forma estruturada. O custo é de segundos
para N=10, por isso é um passo pedido (botão / parâmetro), não automático em todos os resultados."""
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from loguru import logger

from backend.agents.group2_search.product_page import PageFacts, fetch_product_page, read_product_page
from backend.schemas.ranking import RankedProduct
from backend.services.tax_calculator import calc_taxes

PRICE_TOLERANCE = 0.02            # diferença de preço (2%) a partir da qual se avisa


def apply_facts(item: RankedProduct, facts: PageFacts, store_cfg: dict, dest_country: str = "PT") -> RankedProduct:
    """Aplica os factos da página ao item (devolve o mesmo objeto alterado)."""
    p = item.product
    changed_cost = False

    shipping = facts.shipping
    if shipping is not None and p.original_price and p.original_currency and p.price:
        shipping = round(shipping / (p.original_price / p.price), 2)   # portes na moeda da loja -> EUR (mesma taxa do preço)

    if shipping is not None and item.shipping is None:
        item.shipping = shipping
        item.warnings = [w for w in item.warnings if not w.startswith("Portes desconhecidos")]
        changed_cost = True
        if shipping == 0.0:
            item.warnings.append("Portes grátis confirmados na página do produto.")
    elif shipping is not None and item.shipping is not None and abs(shipping - item.shipping) > 0.01:
        item.warnings.append(f"Portes na página ({shipping:.2f} €) diferem do estimado ({item.shipping:.2f} €).")

    if facts.in_stock is False:
        item.stock_confirmed = False
        if p.in_stock:                           # a listagem dizia que havia: corrige
            item.product = p.model_copy(update={"in_stock": False})
            item.warnings.append("Indisponível na página do produto (esgotado).")
            item.score = max(0.0, item.score - 50.0)
    elif facts.in_stock is True:
        item.stock_confirmed = True
        if not p.in_stock:                       # a listagem estava desatualizada: voltou a haver stock
            item.product = p.model_copy(update={"in_stock": True})
        item.warnings = [w for w in item.warnings if "indispon" not in w.lower() and not w.startswith("Esgotado na loja")]

    if facts.delivery_days is not None:
        item.delivery_days, item.delivery_estimated = facts.delivery_days, False

    if (facts.price and p.price and (facts.currency or "EUR").upper() == (p.currency or "EUR").upper()
            and abs(facts.price - p.price) / p.price > PRICE_TOLERANCE):
        item.warnings.append(f"Preço na página ({facts.price:.2f}) difere da listagem ({p.price:.2f}).")

    if changed_cost:
        taxes, _ = calc_taxes(p.price, item.shipping or 0.0, store_cfg.get("region", "PT"),
                              store_cfg.get("duty_rate", 0.0), store_cfg.get("low_value_flat_duty"), dest_country,
                              store_cfg.get("vat_included", False))
        item.taxes = taxes
        item.total_cost = round(p.price + (item.shipping or 0.0) + taxes, 2)
    return item


def gather_facts(
    items: list[RankedProduct],
    store_cfgs: dict,
    top: int = 10,
    workers: int = 5,
    fetch: Optional[Callable[[str, str], str]] = None,
) -> tuple[dict[str, PageFacts], dict[str, str]]:
    """Abre a página dos `top` primeiros (em paralelo). Devolve ({url: factos}, {url: erro}).
    Separado de apply_facts para a interface guardar os factos e reaplicá-los quando a lista é recalculada."""
    facts: dict[str, PageFacts] = {}
    errors: dict[str, str] = {}
    fetch = fetch or (lambda url, country: fetch_product_page(url, country))

    def one(item: RankedProduct) -> tuple[str, Optional[PageFacts], Optional[str]]:
        cfg = store_cfgs.get(item.product.store, {})
        try:
            return item.product.url, read_product_page(fetch(item.product.url, cfg.get("country", "PT"))), None
        except Exception as e:                               # noqa: BLE001
            return item.product.url, None, f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for url, f, err in pool.map(one, items[:top]):
            if err:
                errors[url] = err
                logger.debug(f"refine {url}: {err}")
            else:
                facts[url] = f
    return facts, errors


def refine_top(
    items: list[RankedProduct],
    store_cfgs: dict,
    top: int = 10,
    workers: int = 5,
    fetch: Optional[Callable[[str, str], str]] = None,
    dest_country: str = "PT",
) -> tuple[list[RankedProduct], dict[str, str]]:
    """Refina os `top` primeiros. Devolve (itens, erros por URL). Um erro numa loja não afeta as outras."""
    facts, errors = gather_facts(items, store_cfgs, top, workers, fetch)
    for item in items[:top]:
        f = facts.get(item.product.url)
        if f:
            apply_facts(item, f, store_cfgs.get(item.product.store, {}), dest_country)
    return items, errors
