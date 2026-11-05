"""Agente 17 (Alertas / sniping): atualiza o preço real dos favoritos a partir da página de cada produto.

Antes, o histórico só crescia quando o utilizador voltava a pesquisar o produto, por isso os alertas de
queda de preço quase nunca disparavam. Agora `refresh_favorites` abre a página de cada favorito, lê o preço
e grava no histórico; `scripts/run_alerts.py` repete isto de tempos a tempos."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents.group2_search.product_page import fetch_product_page, read_product_page
from backend.db.models import LOCAL_OWNER, Favorite, FavoriteFolder, PriceHistory, Product
from backend.services import currency as fx

MIN_REPEAT_HOURS = 6


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def record_price(db: Session, product: Product, price: float, in_stock: bool = True,
                 now: Optional[datetime] = None) -> bool:
    """Grava o preço se mudou ou se o último registo tem mais de MIN_REPEAT_HOURS. True se gravou."""
    now = now or datetime.now(timezone.utc)
    last = db.scalars(
        select(PriceHistory).where(PriceHistory.product_id == product.id)
        .order_by(PriceHistory.recorded_at.desc())
    ).first()
    if last is not None and last.price == price and now - _aware(last.recorded_at) <= timedelta(hours=MIN_REPEAT_HOURS):
        return False
    db.add(PriceHistory(
        product_id=product.id, price=price, shipping=0.0, shipping_known=False, taxes=0.0,
        total_cost=price, currency="EUR", in_stock=in_stock, recorded_at=now,
    ))
    product.last_seen = now
    return True


def refresh_favorites(
    db: Session,
    fetch: Optional[Callable[[str, str], str]] = None,
    workers: int = 4,
    store_cfgs: Optional[dict] = None,
    owner: Optional[str] = LOCAL_OWNER,
) -> dict:
    """Atualiza o preço de cada favorito (produtos únicos). Devolve {'checked', 'recorded', 'errors': {url: motivo}}."""
    if store_cfgs is None:
        from backend.agents.group2_search.stores import STORES
        store_cfgs = STORES
    fetch = fetch or (lambda url, country: fetch_product_page(url, country))

    stmt = select(Favorite)
    if owner is not None:                    # None = favoritos de todos (tarefa de fundo)
        stmt = stmt.join(FavoriteFolder).where(FavoriteFolder.owner == owner)
    products = {f.product_id: f.product for f in db.scalars(stmt)}
    result = {"checked": 0, "recorded": 0, "errors": {}}

    def one(prod: Product):
        cfg = store_cfgs.get(prod.store, {})
        try:
            return prod, read_product_page(fetch(prod.url, cfg.get("country", "PT"))), None
        except Exception as e:                               # noqa: BLE001
            return prod, None, f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        outcomes = list(pool.map(one, products.values()))

    for prod, facts, err in outcomes:                        # a base de dados só é tocada nesta thread
        result["checked"] += 1
        if err:
            result["errors"][prod.url] = err
            continue
        if not facts.price:
            result["errors"][prod.url] = "a página não indica o preço de forma estruturada"
            continue
        converted = fx.to_eur(facts.price, facts.currency)
        if converted is None:
            result["errors"][prod.url] = f"moeda desconhecida: {facts.currency}"
            continue
        if record_price(db, prod, converted[0], in_stock=facts.in_stock is not False):
            result["recorded"] += 1
    db.commit()
    return result
