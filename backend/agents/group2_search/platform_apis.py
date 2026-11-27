"""Conectores de plataformas de comércio eletrónico (APIs JSON de pesquisa).

Muitas lojas usam plataformas conhecidas cuja pesquisa tem um endpoint JSON público: mais leve, mais estável
e menos protegido que o HTML (sem JavaScript, sem seletores). Cada conector sabe: construir o URL, os cabeçalhos
e converter a resposta em produtos {title, url, price, currency, image, external_id, in_stock}.

Deteção: em vez de reconhecer a plataforma no HTML (frágil), sonda-se o próprio endpoint; o primeiro que devolver
produtos relevantes ganha. Nada é inventado: sem produtos reais, a plataforma não é atribuída."""
import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import quote, quote_plus, urljoin

from backend.utils.parsing import parse_price

JSON_HEADERS = {"Accept": "application/json, text/plain, */*"}


@dataclass(frozen=True)
class Platform:
    name: str
    api_path: str                       # com {q}
    html_path: str                      # ligação direta para o utilizador, com {q}
    headers: dict
    parse: Callable[[Any, str], list[dict]]


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if 0 < v < math.inf else None
    n = parse_price(str(v))
    return n if n is not None and math.isfinite(n) else None


def _item(title: Any, url: Any, price: Any, base: str, currency: Any = None, image: Any = None,
          ext_id: Any = None, in_stock: Any = True) -> Optional[dict]:
    price = _num(price)
    if not (isinstance(title, str) and title.strip() and isinstance(url, str) and url.strip() and price):
        return None
    if isinstance(image, dict):
        image = image.get("url") or image.get("src")
    full_url = urljoin(base, url.strip())
    if not full_url.lower().startswith(("http://", "https://")):          # javascript:, data:... não são ligações de produto
        return None
    if isinstance(image, str) and image:
        image = urljoin(base, image)
        image = image if image.lower().startswith(("http://", "https://")) else None
    return {
        "title": title.strip(), "url": full_url, "price": price,
        "currency": currency.upper() if isinstance(currency, str) and len(currency) == 3 else None,
        "image": image if isinstance(image, str) and image else None,
        "external_id": str(ext_id) if ext_id not in (None, "") else "", "in_stock": in_stock is not False,
    }


def _load(text: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    return json.loads(text)


# ---------- Shopify ----------
def parse_shopify(text: Any, base: str) -> list[dict]:
    data = _load(text)
    products = ((data.get("resources") or {}).get("results") or {}).get("products") or []
    out = []
    for p in products:
        it = _item(p.get("title"), p.get("url") or (f"/products/{p['handle']}" if p.get("handle") else None),
                   p.get("price"), base, image=p.get("image") or p.get("featured_image"),
                   ext_id=p.get("id"), in_stock=p.get("available", True))
        if it:
            it["url"] = it["url"].split("?", 1)[0]               # tira o rasto de posição (?_pos=1&_sid=...)
            out.append(it)
    return out


# ---------- WooCommerce (Store API) ----------
def parse_woocommerce(text: Any, base: str) -> list[dict]:
    data = _load(text)
    if not isinstance(data, list):
        return []
    out = []
    for p in data:
        prices = p.get("prices") or {}
        minor = prices.get("currency_minor_unit", 2)
        raw = prices.get("price")
        try:
            price = int(raw) / (10 ** int(minor))
        except (TypeError, ValueError):
            price = None
        images = p.get("images") or []
        it = _item(p.get("name"), p.get("permalink"), price, base, currency=prices.get("currency_code"),
                   image=(images[0].get("src") if images and isinstance(images[0], dict) else None),
                   ext_id=p.get("id"), in_stock=p.get("is_in_stock", True))
        if it:
            out.append(it)
    return out


# ---------- PrestaShop 1.7+ (pesquisa AJAX) ----------
def parse_prestashop(text: Any, base: str) -> list[dict]:
    data = _load(text)
    products = data.get("products") if isinstance(data, dict) else None
    out = []
    for p in products or []:
        if not isinstance(p, dict):
            continue
        cover = p.get("cover") or {}
        image = None
        if isinstance(cover, dict):
            by_size = cover.get("bySize") or {}
            for size in ("home_default", "medium_default", "large_default"):
                if isinstance(by_size.get(size), dict) and by_size[size].get("url"):
                    image = by_size[size]["url"]
                    break
            if not image and isinstance(cover.get("large"), dict):
                image = cover["large"].get("url")
        price = p.get("price_amount") if p.get("price_amount") is not None else p.get("price")
        it = _item(p.get("name"), p.get("url") or p.get("link"), price, base, image=image,
                   ext_id=p.get("id_product") or p.get("id"), in_stock=p.get("quantity") not in (0, "0"))
        if it:
            out.append(it)
    return out


# ---------- VTEX ----------
def parse_vtex(text: Any, base: str) -> list[dict]:
    data = _load(text)
    if not isinstance(data, list):
        return []
    out = []
    for p in data:
        try:
            sku = p["items"][0]
            offer = sku["sellers"][0]["commertialOffer"]
            price = offer.get("Price")
            image = (sku.get("images") or [{}])[0].get("imageUrl")
            avail = offer.get("AvailableQuantity", 1) > 0
        except (KeyError, IndexError, TypeError):
            continue
        it = _item(p.get("productName"), p.get("link") or p.get("linkText"), price, base, image=image,
                   ext_id=p.get("productId"), in_stock=avail)
        if it:
            out.append(it)
    return out


# ---------- VTEX Intelligent Search (lojas VTEX IO, a versão mais recente) ----------
def parse_vtex_is(text: Any, base: str) -> list[dict]:
    data = _load(text)
    products = data.get("products") if isinstance(data, dict) else None
    if not isinstance(products, list):
        return []
    out = []
    for p in products:
        if not isinstance(p, dict):
            continue
        price, image, avail = None, None, True
        try:
            sku = p["items"][0]
            offer = sku["sellers"][0]["commertialOffer"]
            price = offer.get("Price")
            image = (sku.get("images") or [{}])[0].get("imageUrl")
            avail = (offer.get("AvailableQuantity") or 0) > 0
        except (KeyError, IndexError, TypeError):
            pass
        if not price:
            price = (((p.get("priceRange") or {}).get("sellingPrice") or {}).get("lowPrice"))
        link = p.get("link") or (f"/{p['linkText']}/p" if p.get("linkText") else None)
        it = _item(p.get("productName"), link, price, base, image=image, ext_id=p.get("productId"), in_stock=avail)
        if it:
            out.append(it)
    return out


# ---------- Magento 2 (GraphQL por GET) ----------
_MAGENTO_QUERY = ('{products(search:"%s",pageSize:24){items{name sku canonical_url url_key url_suffix stock_status '
                  'small_image{url} price_range{minimum_price{final_price{value currency}}}}}}')


def parse_magento(text: Any, base: str) -> list[dict]:
    data = _load(text)
    items = (((data.get("data") or {}).get("products") or {}).get("items")) if isinstance(data, dict) else None
    out = []
    for p in items or []:
        mp = ((p.get("price_range") or {}).get("minimum_price") or {}).get("final_price") or {}
        url = p.get("canonical_url") or (f"/{p['url_key']}{p.get('url_suffix') or '.html'}" if p.get("url_key") else None)
        it = _item(p.get("name"), url, mp.get("value"), base, currency=mp.get("currency"), image=p.get("small_image"),
                   ext_id=p.get("sku"), in_stock=p.get("stock_status") != "OUT_OF_STOCK")
        if it:
            out.append(it)
    return out


PLATFORMS: dict[str, Platform] = {
    "shopify": Platform("shopify", "/search/suggest.json?q={q}&resources[type]=product&resources[limit]=10&resources[options][unavailable_products]=last",
                        "/search?q={q}&type=product", JSON_HEADERS, parse_shopify),
    "woocommerce": Platform("woocommerce", "/wp-json/wc/store/v1/products?search={q}&per_page=40",
                            "/?s={q}&post_type=product", JSON_HEADERS, parse_woocommerce),
    "prestashop": Platform("prestashop", "/?controller=search&s={q}&resultsPerPage=24",
                           "/?controller=search&s={q}", {**JSON_HEADERS, "X-Requested-With": "XMLHttpRequest"}, parse_prestashop),
    "vtex": Platform("vtex", "/api/catalog_system/pub/products/search?ft={q}&_from=0&_to=23",
                     "/{q}?_q={q}&map=ft", JSON_HEADERS, parse_vtex),
    "magento": Platform("magento", "/graphql?query={q}", "/catalogsearch/result/?q={q}", JSON_HEADERS, parse_magento),
    # WooCommerce anterior à 6.x: a mesma Store API sem o "/v1" (muitas lojas pequenas nunca atualizaram).
    "woocommerce_legacy": Platform("woocommerce_legacy", "/wp-json/wc/store/products?search={q}&per_page=40",
                                   "/?s={q}&post_type=product", JSON_HEADERS, parse_woocommerce),
    "vtex_is": Platform("vtex_is", "/api/io/_v/api/intelligent-search/product_search/?query={q}&count=24",
                        "/{q}?_q={q}&map=ft", JSON_HEADERS, parse_vtex_is),
}
# Do endpoint mais comum para o menos. As variantes (legacy, vtex_is) só são tentadas depois das principais.
ORDER = ("shopify", "woocommerce", "prestashop", "vtex", "magento", "woocommerce_legacy", "vtex_is")


def api_url(platform: str, base_url: str, term: str) -> str:
    """URL do endpoint de pesquisa da plataforma para `term`."""
    base = base_url.rstrip("/")
    if platform == "magento":
        return base + "/graphql?query=" + quote(_MAGENTO_QUERY % term.replace('"', ""), safe="")
    return base + PLATFORMS[platform].api_path.replace("{q}", quote_plus(term))


def html_search_template(platform: str, base_url: str) -> str:
    """Ligação de pesquisa no site (para o utilizador), com {q}."""
    return base_url.rstrip("/") + PLATFORMS[platform].html_path


def parse_response(platform: str, text: Any, base_url: str) -> list[dict]:
    """Produtos da resposta da plataforma. Resposta inválida ou de outro formato -> []."""
    try:
        return PLATFORMS[platform].parse(text, base_url)
    except (ValueError, TypeError, AttributeError, KeyError):
        return []


def discover_api(
    base_url: str,
    term: str,
    fetch: Callable[..., str],
    relevant: Callable[[list[dict]], int],
    min_products: int = 3,
    platforms: tuple[str, ...] = ORDER,
) -> tuple[Optional[str], list[dict]]:
    """Devolve (plataforma, produtos) da primeira plataforma cujo endpoint responde com `min_products`
    produtos relevantes para `term`; ou (None, []). fetch(url, headers) -> texto da resposta (levanta se falhar)."""
    for name in platforms:
        plat = PLATFORMS[name]
        try:
            text = fetch(api_url(name, base_url, term), plat.headers)
        except Exception:                                           # noqa: BLE001
            continue
        items = parse_response(name, text, base_url)
        if relevant(items) >= min_products:
            return name, items
    return None, []
