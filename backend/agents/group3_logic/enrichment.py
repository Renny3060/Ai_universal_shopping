"""Enriquece cada resultado com garantia, prazo/origem do envio e risco do vendedor (Pilares 3 e 4)."""
from backend.schemas.ranking import RankedProduct
from backend.services.delivery import estimate_delivery
from backend.services.regions import store_region
from backend.services.vendor_filter import HIGH, assess_vendor
from backend.services.warranty import estimate_warranty


def enrich(items: list[RankedProduct], store_cfgs: dict, user_country: str = "PT") -> list[RankedProduct]:
    """Preenche os campos novos de cada item (altera e devolve a mesma lista)."""
    for item in items:
        p = item.product
        cfg = store_cfgs.get(p.store, {})

        if cfg.get("digital"):                  # entrega imediata por download/licença: nada a estimar
            item.delivery_days, item.delivery_estimated, item.ships_from = 0, False, None
            item.warranty_months, item.warranty_estimated = None, False
            item.store_region = store_region(cfg)
            vendor = assess_vendor(p.store, p.seller_name, p.seller_rating, cfg)
            item.vendor_risk, item.vendor_note = vendor.risk, vendor.reason
            continue

        delivery = estimate_delivery(cfg, user_country, p.delivery_days, p.origin_country)
        item.delivery_days, item.delivery_estimated = delivery.days, delivery.estimated
        item.ships_from = delivery.ships_from
        item.store_region = store_region(cfg)

        warranty = estimate_warranty(p.condition, cfg, p.warranty_months, delivery.ships_from)
        item.warranty_months, item.warranty_estimated = warranty.months, warranty.estimated
        if warranty.months is None:
            item.warnings.append(warranty.note)

        vendor = assess_vendor(p.store, p.seller_name, p.seller_rating, cfg)
        item.vendor_risk, item.vendor_note = vendor.risk, vendor.reason
        if vendor.risk == HIGH:
            item.warnings.append("Vendedor de risco alto: " + vendor.reason)
    return items
