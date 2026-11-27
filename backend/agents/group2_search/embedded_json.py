"""Produtos escondidos em JSON dentro da página (Next.js, Nuxt, estados iniciais de SPAs).

Muitas lojas modernas não têm JSON-LD nem HTML com cartões, mas entregam a lista completa em
`<script id="__NEXT_DATA__">`, `<script type="application/json">` ou `window.__ALGO__ = {...}`.
Em vez de um parser por loja, percorre-se qualquer JSON à procura de objetos com cara de produto:
um nome, um preço numérico e um endereço. Nada é inventado: sem os três campos, o objeto é ignorado."""
import json
import math
import re
from typing import Any, Iterator, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.agents.group2_search.html_scripts import script_blocks
from backend.utils.parsing import parse_price

TITLE_KEYS = ("name", "title", "productName", "product_name", "displayName", "label", "itemName")
URL_KEYS = ("url", "link", "href", "productUrl", "product_url", "canonicalUrl", "pdpUrl", "permalink", "slug", "uri")
ID_KEYS = ("id", "sku", "productId", "product_id", "itemId", "code", "articleNumber", "ean")
IMAGE_KEYS = ("image", "imageUrl", "image_url", "thumbnail", "img", "picture", "mainImage", "photo")
PRICE_KEYS = ("price", "salePrice", "sellingPrice", "finalPrice", "currentPrice", "priceValue",
              "price_value", "amount", "specialPrice", "offerPrice", "minPrice", "lowPrice", "unitPrice")
CURRENCY_KEYS = ("currency", "currencyCode", "priceCurrency")
NESTED_PRICE = ("value", "amount", "current", "now", "final", "sale", "selling", "price", "min", "regular")
MIN_ITEMS = 3                       # menos que isto num mesmo JSON não parece uma listagem
MAX_DEPTH = 14
MAX_TITLE = 300

_ASSIGN = re.compile(r"(?:window\.|var\s+|let\s+|const\s+)?(__[A-Z0-9_]+__|[A-Za-z_$][\w$.]*(?:STATE|DATA|PRELOADED)[\w$]*)\s*=\s*(?=[{\[])")


def _json_blobs(html: str, soup: Optional[BeautifulSoup] = None) -> Iterator[Any]:
    """Todos os blocos JSON legíveis da página (scripts JSON e atribuições window.X = {...})."""
    decoder = json.JSONDecoder()
    for attrs, body in script_blocks(html):              # por regex: sem construir o DOM da página
        text = body.strip()
        if not text:
            continue
        low = attrs.lower()
        if "ld+json" in low:
            continue                                     # já tratado em jsonld.py
        if "json" in low or "__next_data__" in low or "__nuxt_data__" in low:
            try:
                yield json.loads(text)
            except ValueError:
                pass
            continue
        for m in _ASSIGN.finditer(text):
            try:
                obj, _ = decoder.raw_decode(text[m.end():])
            except ValueError:
                continue
            yield obj


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, "", [], {}):
            return d[k]
    return None


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if 0 < value < math.inf else None          # NaN/Infinity vêm do json.loads
    if isinstance(value, str):
        n = parse_price(value)
        return n if n is not None and math.isfinite(n) else None
    if isinstance(value, dict):
        for k in NESTED_PRICE:
            if k in value:
                n = _num(value[k])
                if n:
                    return n
    return None


def _text(value: Any) -> Optional[str]:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):                          # {"pt": "..."} ou {"value": "..."}
        for v in value.values():
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def _image(value: Any, base: str) -> Optional[str]:
    if isinstance(value, list) and value:
        value = value[0]
    if isinstance(value, dict):
        value = _first(value, ("url", "src", "href", "large", "medium"))
    if not (isinstance(value, str) and value):
        return None
    full = urljoin(base, value)
    return full if full.lower().startswith(("http://", "https://")) else None


def _as_product(d: dict, base: str) -> Optional[dict]:
    title = _text(_first(d, TITLE_KEYS))
    if not title or len(title) < 4 or len(title) > MAX_TITLE:
        return None
    price = None
    for k in PRICE_KEYS:
        if k in d:
            price = _num(d[k])
            if price:
                break
    if not price:
        return None
    raw_url = _first(d, URL_KEYS)
    if not isinstance(raw_url, str) or not raw_url.strip() or raw_url.strip().startswith("#"):
        return None
    ext_id = _first(d, ID_KEYS)
    currency = _first(d, CURRENCY_KEYS)
    if currency is None:                              # moeda dentro do objeto do preço: {"value": 9.9, "currency": "EUR"}
        for k in PRICE_KEYS:
            if isinstance(d.get(k), dict):
                currency = _first(d[k], CURRENCY_KEYS)
                if currency:
                    break
    full_url = urljoin(base, raw_url.strip())
    if not full_url.lower().startswith(("http://", "https://")):      # javascript:, data:, mailto:... nunca são produtos
        return None
    return {
        "external_id": str(ext_id) if isinstance(ext_id, (str, int)) else "",
        "title": title,
        "url": full_url,
        "price": price,
        "currency": currency if isinstance(currency, str) and len(currency) == 3 else None,
        "image": _image(_first(d, IMAGE_KEYS), base),
        "in_stock": d.get("inStock", d.get("in_stock", d.get("available", True))) is not False,
    }


def _walk(node: Any, depth: int = 0) -> Iterator[list]:
    """Cada lista de objetos encontrada, para avaliar se é uma listagem de produtos."""
    if depth > MAX_DEPTH:
        return
    if isinstance(node, list):
        if node and all(isinstance(x, dict) for x in node):
            yield node
        for x in node:
            yield from _walk(x, depth + 1)
    elif isinstance(node, dict):
        for v in node.values():
            yield from _walk(v, depth + 1)


def _extract_embedded_products(html: str, base_url: str = "", soup: Optional[BeautifulSoup] = None) -> list[dict]:
    """Produtos de um JSON da página. Fica com a MAIOR listagem encontrada (a lista de resultados,
    não o carrossel de recomendações) e só a aceita com pelo menos MIN_ITEMS produtos únicos."""
    best: list[dict] = []
    for blob in _json_blobs(html, soup):
        for lst in _walk(blob):
            items, seen = [], set()
            for d in lst:
                p = _as_product(d, base_url)
                if p and p["url"] not in seen:
                    seen.add(p["url"])
                    items.append(p)
            if len(items) >= MIN_ITEMS and len(items) > len(best):
                best = items
    return best


def extract_embedded_products(html: str, base_url: str = "", soup: Optional[BeautifulSoup] = None) -> list[dict]:
    """Igual a `_extract_embedded_products`, mas uma página hostil (JSON aninhado a milhares de níveis) devolve [] em vez de rebentar."""
    try:
        return _extract_embedded_products(html, base_url, soup)
    except RecursionError:
        return []
