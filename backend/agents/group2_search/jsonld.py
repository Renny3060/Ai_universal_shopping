import json
import math
from typing import Any, Iterator, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.agents.group2_search.html_scripts import script_blocks
from backend.utils.parsing import parse_price

JSONLD_SELECTOR = 'script[type="application/ld+json"]'


def _http_url(url: str):
    return url if url.lower().startswith(("http://", "https://")) else None


def _as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _types(node: dict) -> set[str]:
    return {str(t) for t in _as_list(node.get("@type"))}


def _walk(node: Any) -> Iterator[dict]:
    """Percorre o JSON-LD (listas, @graph, ItemList/ListItem) e devolve nós Product."""
    if isinstance(node, list):
        for n in node:
            yield from _walk(n)
        return
    if not isinstance(node, dict):
        return
    kinds = _types(node)
    if "Product" in kinds:
        yield node
    for key in ("@graph", "itemListElement", "item", "mainEntity"):
        if key in node:
            yield from _walk(node[key])


def _price_of(offers: Any) -> tuple[Optional[float], Optional[str], bool]:
    """(preço, moeda, em stock) da primeira oferta com preço único. AggregateOffer é ignorada."""
    for offer in _as_list(offers):
        if not isinstance(offer, dict) or "AggregateOffer" in _types(offer):
            continue
        raw = offer.get("price")
        if raw is None or isinstance(raw, bool):
            continue
        price = float(raw) if isinstance(raw, (int, float)) else parse_price(str(raw))
        if not price or price <= 0 or not math.isfinite(price):      # json.loads aceita NaN/Infinity
            continue
        availability = str(offer.get("availability", "")).lower()
        in_stock = not any(w in availability for w in ("outofstock", "soldout", "discontinued"))
        return price, offer.get("priceCurrency"), in_stock
    return None, None, True


def _ld_texts(html: str, soup: Optional[BeautifulSoup]) -> Iterator[str]:
    """Conteúdo de cada <script type="application/ld+json">. Sem `soup`, lê por regex (sem construir o DOM)."""
    if soup is not None:
        for block in soup.select(JSONLD_SELECTOR):
            yield block.string or block.get_text() or ""
        return
    for attrs, body in script_blocks(html):
        if "ld+json" in attrs.lower():
            yield body.strip()


def _extract_products(html: str, base_url: str = "", soup: Optional[BeautifulSoup] = None) -> list[dict]:
    """Produtos com nome, URL e preço único no JSON-LD da página (schema.org).
    Funciona em muitas lojas sem seletores CSS. Devolve [] se a loja não o publicar."""
    out: list[dict] = []
    seen: set[str] = set()
    for text in _ld_texts(html, soup):
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            continue
        for prod in _walk(data):
            name = str(prod.get("name") or "").strip()
            url = prod.get("url")
            if isinstance(url, list):
                url = url[0] if url else None
            price, currency, in_stock = _price_of(prod.get("offers"))
            if not (name and url and price):
                continue
            full_url = urljoin(base_url, str(url))
            if not full_url.lower().startswith(("http://", "https://")) or full_url in seen:   # sem javascript:/data:
                continue
            seen.add(full_url)
            image = prod.get("image")
            if isinstance(image, list):
                image = image[0] if image else None
            if isinstance(image, dict):
                image = image.get("url")
            out.append({
                "title": name,
                "url": full_url,
                "price": price,
                "currency": currency or "EUR",
                "image": _http_url(urljoin(base_url, str(image))) if image else None,
                "external_id": str(prod.get("sku") or prod.get("productID") or ""),
                "in_stock": in_stock,
            })
    return out


def extract_products(html: str, base_url: str = "", soup: Optional[BeautifulSoup] = None) -> list[dict]:
    """Igual a `_extract_products`, mas uma página hostil (JSON aninhado a milhares de níveis) devolve [] em vez de rebentar."""
    try:
        return _extract_products(html, base_url, soup)
    except RecursionError:
        return []
