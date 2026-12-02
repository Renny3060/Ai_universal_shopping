"""Lê os factos de UMA página de produto: preço, stock, portes e prazo de entrega.

Alimenta os agentes 10 (portes/prazos), 12 (stock em tempo real) e 17 (atualização de preços dos favoritos).
Só usa dados estruturados (schema.org/meta) e frases explícitas de portes. Quando a página não diz,
o campo fica None: nunca se assume "em stock" nem "portes grátis" por falta de informação."""
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from bs4 import BeautifulSoup

from backend.utils.parsing import parse_price

IN_STOCK_WORDS = ("instock", "limitedavailability", "onlineonly", "instoreonly", "presale", "preorder")
OUT_WORDS = ("outofstock", "soldout", "discontinued")
OUT_TEXT = re.compile(r"(esgotad|sem\s+stock|indispon[ií]vel|sin\s+stock|agotad|no\s+disponible|out\s+of\s+stock|sold\s+out|"
                      r"[ée]puis[ée]|rupture|ausverkauft|nicht\s+(?:auf\s+lager|verf[uü]gbar)|non\s+disponibile|esaurito)", re.I)
IN_TEXT = re.compile(r"(em\s+stock|dispon[ií]vel|en\s+stock|disponible|in\s+stock|en\s+stock|auf\s+lager|disponibile|"
                     r"pronto\s+a\s+enviar|envio\s+imediato)", re.I)
STOCK_AREA = re.compile(r"(stock|availab|disponib|estoque)", re.I)
FREE_SHIPPING = re.compile(
    r"(portes?\s+gr[aá]tis|envio\s+gr[aá]tis|portes?\s+gratuitos?|envio\s+gratuito|free\s+(?:standard\s+)?(?:shipping|delivery)|"
    r"livraison\s+(?:gratuite|offerte)|versandkostenfrei|kostenloser\s+versand|env[ií]o\s+gratis|"
    r"spedizione\s+gratuita|gratis\s+verzending|verzendkosten:?\s*gratis)", re.I)
SHIPPING_COST = re.compile(
    r"(?:portes?|envio|shipping|delivery|livraison|versand(?:kosten)?|env[ií]o|spedizione|verzending(?:skosten)?)"
    r"[^\d\n]{0,30}?(?:[€$£]\s*(\d{1,3}(?:[.,]\d{2}))|(\d{1,3}(?:[.,]\d{2}))\s*(?:€|eur|\$|£|usd|gbp))", re.I)


@dataclass
class PageFacts:
    price: Optional[float] = None
    currency: Optional[str] = None
    in_stock: Optional[bool] = None            # None = a página não diz
    shipping: Optional[float] = None           # None = desconhecido; 0.0 = grátis
    delivery_days: Optional[int] = None
    sources: dict[str, str] = field(default_factory=dict)      # campo -> de onde veio (jsonld/meta/texto)


def _list(v: Any) -> list:
    return [] if v is None else v if isinstance(v, list) else [v]


def _product_nodes(node: Any) -> Iterator[dict]:
    if isinstance(node, list):
        for n in node:
            yield from _product_nodes(n)
    elif isinstance(node, dict):
        if "Product" in {str(t) for t in _list(node.get("@type"))}:
            yield node
        for k in ("@graph", "mainEntity", "itemListElement", "item"):
            if k in node:
                yield from _product_nodes(node[k])


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None          # json.loads aceita NaN/Infinity
    n = parse_price(str(v)) if v is not None else None
    return n if n is not None and math.isfinite(n) else None


def _offer_facts(offers: Any, facts: PageFacts) -> None:
    for offer in _list(offers):
        if not isinstance(offer, dict):
            continue
        kinds = {str(t) for t in _list(offer.get("@type"))}
        price = _number(offer.get("price") if "AggregateOffer" not in kinds else offer.get("lowPrice"))
        if price and price > 0 and facts.price is None:
            facts.price, facts.currency = price, offer.get("priceCurrency")
            facts.sources["price"] = "jsonld"
        avail = str(offer.get("availability", "")).lower()
        if avail and facts.in_stock is None:
            if any(w in avail for w in OUT_WORDS):
                facts.in_stock, facts.sources["in_stock"] = False, "jsonld"
            elif any(w in avail for w in IN_STOCK_WORDS):
                facts.in_stock, facts.sources["in_stock"] = True, "jsonld"
        for sd in _list(offer.get("shippingDetails")):
            if not isinstance(sd, dict):
                continue
            rate = sd.get("shippingRate")
            value = _number(rate.get("value")) if isinstance(rate, dict) else None
            if value is not None and facts.shipping is None and value >= 0:
                facts.shipping, facts.sources["shipping"] = value, "jsonld"
            dt = sd.get("deliveryTime")
            if isinstance(dt, dict) and facts.delivery_days is None:
                transit = dt.get("transitTime")
                days = _number(transit.get("maxValue") or transit.get("minValue")) if isinstance(transit, dict) else None
                handling = dt.get("handlingTime")
                extra = _number(handling.get("maxValue")) if isinstance(handling, dict) else 0
                if days:
                    facts.delivery_days = int(days + (extra or 0))
                    facts.sources["delivery_days"] = "jsonld"


def read_product_page(html: str) -> PageFacts:
    facts = PageFacts()
    soup = BeautifulSoup(html, "lxml")

    for block in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(block.string or block.get_text() or "")
        except (ValueError, TypeError, RecursionError):
            continue
        try:
            for prod in _product_nodes(data):
                _offer_facts(prod.get("offers"), facts)
        except RecursionError:                                  # JSON-LD hostil aninhado a milhares de níveis
            continue

    def meta(*names: str) -> Optional[str]:
        for n in names:
            tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if tag and tag.get("content"):
                return tag["content"]
        return None

    if facts.price is None:
        p = _number(meta("product:price:amount", "og:price:amount", "twitter:data1"))
        if p and p > 0:
            facts.price, facts.currency = p, meta("product:price:currency", "og:price:currency")
            facts.sources["price"] = "meta"
    if facts.in_stock is None:
        avail = (meta("product:availability", "og:availability") or "").lower().replace(" ", "")
        if avail:
            if any(w in avail for w in OUT_WORDS):
                facts.in_stock, facts.sources["in_stock"] = False, "meta"
            elif any(w in avail for w in IN_STOCK_WORDS):
                facts.in_stock, facts.sources["in_stock"] = True, "meta"

    if facts.in_stock is None:
        # Sem dados estruturados: só se confia em elementos cuja classe/id fala de stock ou disponibilidade e que são curtos
        # (o texto de uma página inteira tem «esgotado» em produtos relacionados). Esgotado ganha a «disponível».
        found: Optional[bool] = None
        for el in soup.find_all(True, attrs={"class": STOCK_AREA}) + soup.find_all(True, attrs={"id": STOCK_AREA}):
            txt = el.get_text(" ", strip=True)
            if not txt or len(txt) > 60:
                continue
            if OUT_TEXT.search(txt):
                found = False
                break
            if IN_TEXT.search(txt):
                found = True
        if found is not None:
            facts.in_stock, facts.sources["in_stock"] = found, "texto"

    if facts.shipping is None:
        text = soup.get_text(" ", strip=True)
        if FREE_SHIPPING.search(text):
            facts.shipping, facts.sources["shipping"] = 0.0, "texto"
        else:
            m = SHIPPING_COST.search(text)
            if m:
                value = parse_price(m.group(1) or m.group(2))
                if value is not None:
                    facts.shipping, facts.sources["shipping"] = value, "texto"
    return facts


def fetch_product_page(url: str, country: str = "PT", prefer_browser: bool = False,
                       http: Optional[Callable] = None, browser: Optional[Callable] = None) -> str:
    """HTML da página do produto: HTTP primeiro (rápido), browser se for recusado."""
    from backend.agents.group2_search.browser import fetch_html
    from backend.agents.group2_search.http_fetch import BlockedHostError, fetch_http
    from backend.services import robots
    robots.guard(url)
    http, browser = http or fetch_http, browser or fetch_html
    if not prefer_browser:
        try:
            return http(url, country)
        except BlockedHostError:
            raise                                            # SSRF: nunca se tenta o mesmo endereço no browser
        except Exception:                                    # noqa: BLE001 - qualquer falha cai no browser
            pass
    return browser(url)
