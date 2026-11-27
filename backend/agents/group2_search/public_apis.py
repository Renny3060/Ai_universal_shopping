"""Mais APIs de produtos: umas SEM chave (Steam, GOG, CheapShark, iTunes) e outras com chave gratuita
(Google Shopping via SerpApi ou Serper, Google Books, Etsy).

Cada fornecedor tem: uma função `call(client, termo, cfg) -> list[dict]` com produtos normalizados
({external_id, title, url, price, currency, image, condition, shipping, seller, seller_rating, origin})
e, se precisar de chave, o nome da definição no .env. As sem chave estão ativas sempre; as outras só com chave.
Validado ao vivo (sem chave): Steam, GOG, CheapShark, iTunes. Reverb e Mercado Livre recusam sem credenciais (403)
e Google Books dá 429 sem chave: por isso este último é opcional com chave.

Google Shopping (SerpApi/Serper) devolve ofertas de centenas de lojas num só pedido: é o conector de maior alcance."""
import math
import re
from typing import Any, Callable, Optional

import httpx

from backend.config import settings
from backend.utils.parsing import parse_price

SYMBOLS = (("R$", "BRL"), ("US$", "USD"), ("C$", "CAD"), ("A$", "AUD"), ("zł", "PLN"), ("€", "EUR"), ("£", "GBP"), ("$", "USD"))


def dict_only(fn):
    """Parser tolerante: uma resposta que não seja um objeto JSON (ex.: lista de erro, texto, None) dá []."""
    def wrapper(data, *args, **kwargs):
        return fn(data, *args, **kwargs) if isinstance(data, dict) else []
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    return wrapper


def currency_of(text: Any, default: str = "EUR") -> str:
    t = str(text or "")
    for symbol, code in SYMBOLS:
        if symbol in t:
            return code
    m = re.search(r"\b(EUR|USD|GBP|CAD|AUD|CHF|SEK|NOK|DKK|PLN|CZK)\b", t)
    return m.group(1) if m else default


def _item(ext_id: Any, title: Any, url: Any, price: Any, currency: str, image: Any = None, seller: Optional[str] = None,
          origin: Optional[str] = None, condition: str = "new", shipping: Optional[float] = None,
          rating: Optional[float] = None) -> Optional[dict]:
    try:
        value = float(price)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(value) or value <= 0 or not (isinstance(title, str) and title.strip() and isinstance(url, str) and url.startswith("http")):
        return None
    return {"external_id": str(ext_id) if ext_id not in (None, "") else url, "title": title.strip(), "url": url, "price": value,
            "currency": currency, "image": image if isinstance(image, str) else None, "condition": condition,
            "shipping": shipping, "seller": seller, "seller_rating": rating, "origin": origin}


# ---------- Steam (sem chave) ----------
@dict_only
def parse_steam(data: dict, country: str) -> list[dict]:
    out = []
    items = data.get("items")
    for g in items if isinstance(items, list) else []:
        if not isinstance(g, dict):
            continue
        price = g.get("price")
        price = price if isinstance(price, dict) else {}
        if g.get("type") not in (None, "app", "sub", "bundle") or not isinstance(price.get("final"), int):
            continue
        it = _item(g.get("id"), g.get("name"), f"https://store.steampowered.com/{'app' if g.get('type') != 'sub' else 'sub'}/{g.get('id')}/",
                   price["final"] / 100, price.get("currency") or "EUR", g.get("tiny_image"), seller="Steam", origin=country)
        if it:
            out.append(it)
    return out


def call_steam(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    r = client.get("https://store.steampowered.com/api/storesearch/", params={"term": term, "cc": cfg.get("country", "PT"), "l": "portuguese"})
    r.raise_for_status()
    return parse_steam(r.json(), cfg.get("country", "PT"))


# ---------- GOG (sem chave) ----------
@dict_only
def parse_gog(data: dict, country: str) -> list[dict]:
    out = []
    for p in data.get("products") or []:
        if not isinstance(p, dict):
            continue
        money = (p.get("price") or {}).get("finalMoney") or {}
        it = _item(p.get("id"), p.get("title"), p.get("storeLink"), money.get("amount"), money.get("currency") or "EUR",
                   p.get("coverHorizontal") or p.get("coverVertical"), seller="GOG", origin=country)
        if it:
            out.append(it)
    return out


def call_gog(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    country = cfg.get("country", "PT")
    r = client.get("https://catalog.gog.com/v1/catalog", params={
        "query": f"like:{term}", "countryCode": country, "currencyCode": cfg.get("currency", "EUR"), "limit": 48})
    r.raise_for_status()
    return parse_gog(r.json(), country)


# ---------- CheapShark (sem chave): melhores ofertas de jogos em várias lojas ----------
def parse_cheapshark(data: Any) -> list[dict]:
    out = []
    for g in data if isinstance(data, list) else []:
        if not isinstance(g, dict):
            continue
        deal = g.get("cheapestDealID")
        it = _item(g.get("gameID"), g.get("external"), f"https://www.cheapshark.com/redirect?dealID={deal}" if deal else None,
                   g.get("cheapest"), "USD", g.get("thumb"), seller="CheapShark")
        if it:
            out.append(it)
    return out


def call_cheapshark(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    r = client.get("https://www.cheapshark.com/api/1.0/games", params={"title": term, "limit": 30})
    r.raise_for_status()
    return parse_cheapshark(r.json())


# ---------- iTunes / App Store (sem chave): aplicações ----------
@dict_only
def parse_itunes(data: dict, country: str) -> list[dict]:
    out = []
    for r in data.get("results") or []:
        if not isinstance(r, dict):
            continue
        price = r.get("price") if r.get("price") is not None else r.get("trackPrice")
        it = _item(r.get("trackId"), r.get("trackName"), (r.get("trackViewUrl") or "").split("?", 1)[0], price,
                   r.get("currency") or "EUR", r.get("artworkUrl100"), seller=r.get("sellerName") or "Apple", origin=country)
        if it:
            out.append(it)
    return out


def call_itunes(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    # Só aplicações: com e-books os resultados enchem-se de capítulos de 0,49 € que contêm o termo no título e
    # escondem o produto (medido com "elden ring"). Os livros vêm do Google Books, que é específico para isso.
    country = cfg.get("country", "PT")
    r = client.get("https://itunes.apple.com/search", params={"term": term, "country": country, "entity": "software", "limit": 30})
    r.raise_for_status()
    return parse_itunes(r.json(), country)


# ---------- Google Shopping via SerpApi / Serper (chave): centenas de lojas num pedido ----------
@dict_only
def parse_serpapi(data: dict, country: str, default_currency: str = "EUR") -> list[dict]:
    out = []
    for p in data.get("shopping_results") or []:
        if not isinstance(p, dict):
            continue
        price = p.get("extracted_price") if p.get("extracted_price") is not None else parse_price(str(p.get("price") or ""))
        link = p.get("product_link") or p.get("link")
        it = _item(p.get("product_id") or link, p.get("title"), link, price, currency_of(p.get("price"), default_currency),
                   p.get("thumbnail"), seller=p.get("source"), origin=country,
                   condition="used" if "used" in str(p.get("second_hand_condition", "")).lower() or p.get("second_hand_condition") else "new",
                   rating=float(p["rating"]) if isinstance(p.get("rating"), (int, float)) else None)
        if it:
            out.append(it)
    return out


def call_serpapi(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    country = cfg.get("country", "PT")
    r = client.get("https://serpapi.com/search.json", params={
        "engine": "google_shopping", "q": term, "gl": country.lower(), "hl": "pt", "api_key": settings.serpapi_key})
    r.raise_for_status()
    return parse_serpapi(r.json(), country, cfg.get("currency", "EUR"))


@dict_only
def parse_serper(data: dict, country: str, default_currency: str = "EUR") -> list[dict]:
    out = []
    for p in data.get("shopping") or []:
        if not isinstance(p, dict):
            continue
        raw = p.get("price")
        it = _item(p.get("productId") or p.get("link"), p.get("title"), p.get("link"), parse_price(str(raw or "")),
                   currency_of(raw, default_currency), p.get("imageUrl"), seller=p.get("source"), origin=country,
                   rating=float(p["rating"]) if isinstance(p.get("rating"), (int, float)) else None)
        if it:
            out.append(it)
    return out


def call_serper(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    country = cfg.get("country", "PT")
    r = client.post("https://google.serper.dev/shopping", headers={"X-API-KEY": settings.serper_key},
                    json={"q": term, "gl": country.lower(), "hl": "pt", "num": 40})
    r.raise_for_status()
    return parse_serper(r.json(), country, cfg.get("currency", "EUR"))


# ---------- Google Books (chave gratuita): livros à venda ----------
@dict_only
def parse_googlebooks(data: dict, country: str) -> list[dict]:
    out = []
    for v in data.get("items") or []:
        if not isinstance(v, dict):
            continue
        sale = v.get("saleInfo") or {}
        if sale.get("saleability") != "FOR_SALE":
            continue
        price = sale.get("retailPrice") or sale.get("listPrice") or {}
        info = v.get("volumeInfo") or {}
        title = info.get("title") + (f": {info['subtitle']}" if info.get("subtitle") else "") if info.get("title") else None
        it = _item(v.get("id"), title, sale.get("buyLink"), price.get("amount"), price.get("currencyCode") or "EUR",
                   (info.get("imageLinks") or {}).get("thumbnail"), seller="Google Play Livros", origin=country)
        if it:
            out.append(it)
    return out


def call_googlebooks(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    country = cfg.get("country", "PT")
    r = client.get("https://www.googleapis.com/books/v1/volumes", params={
        "q": term, "country": country, "maxResults": 30, "key": settings.google_books_api_key})
    r.raise_for_status()
    return parse_googlebooks(r.json(), country)


# ---------- Etsy (chave) ----------
@dict_only
def parse_etsy(data: dict, country: str) -> list[dict]:
    out = []
    for p in data.get("results") or []:
        if not isinstance(p, dict):
            continue
        price = p.get("price") or {}
        try:
            value = price["amount"] / price.get("divisor", 100)
        except (KeyError, TypeError, ZeroDivisionError, AttributeError):
            continue
        images = p.get("images") or []
        it = _item(p.get("listing_id"), p.get("title"), (p.get("url") or "").split("?", 1)[0], value,
                   price.get("currency_code") or "EUR", images[0].get("url_170x135") if images and isinstance(images[0], dict) else None,
                   seller="Etsy", origin=country)
        if it:
            out.append(it)
    return out


def call_etsy(client: httpx.Client, term: str, cfg: dict) -> list[dict]:
    r = client.get("https://openapi.etsy.com/v3/application/listings/active", headers={"x-api-key": settings.etsy_api_key},
                   params={"keywords": term, "limit": 50, "includes": "Images"})
    r.raise_for_status()
    return parse_etsy(r.json(), cfg.get("country", "PT"))


CALLS: dict[str, Callable[[httpx.Client, str, dict], list[dict]]] = {
    "steam": call_steam, "gog": call_gog, "cheapshark": call_cheapshark, "itunes": call_itunes,
    "serpapi": call_serpapi, "serper": call_serper, "googlebooks": call_googlebooks, "etsy": call_etsy,
}
# Definição do .env que ativa o fornecedor; None = não precisa de chave.
KEY_SETTINGS: dict[str, Optional[str]] = {
    "steam": None, "gog": None, "cheapshark": None, "itunes": None,
    "serpapi": "serpapi_key", "serper": "serper_key", "googlebooks": "google_books_api_key", "etsy": "etsy_api_key",
}


def key_ok(provider: str) -> bool:
    name = KEY_SETTINGS.get(provider)
    return name is None and provider in KEY_SETTINGS or bool(name and getattr(settings, name, ""))


def stores() -> dict[str, dict]:
    """Lojas dos fornecedores disponíveis (sem chave, ou com chave configurada)."""
    country = settings.default_country
    region = "PT" if country == "PT" else "EU"
    common = {"country": country, "region": region, "currency": "EUR"}
    defs = {
        "steam": {"digital": True, "base_url": "https://store.steampowered.com", "search_url": "https://store.steampowered.com/search/?term={q}",
                  "verticals": ["general"]},
        "gog": {"digital": True, "base_url": "https://www.gog.com", "search_url": "https://www.gog.com/en/games?query={q}", "verticals": ["general"]},
        "cheapshark": {"digital": True, "base_url": "https://www.cheapshark.com", "search_url": "https://www.cheapshark.com/browse?title={q}",
                       "verticals": ["general"], "region": "NON_EU"},
        "itunes": {"digital": True, "partial": True, "base_url": "https://apps.apple.com", "search_url": "https://apps.apple.com/{cc}/search?term={q}",
                   "extra_domains": ["books.apple.com", "itunes.apple.com"], "verticals": ["general"]},
        "serpapi": {"base_url": "https://www.google.com", "search_url": "https://www.google.com/search?tbm=shop&q={q}",
                    "any_domain": True, "verticals": ["tech", "general", "cars", "moto"]},
        "serper": {"base_url": "https://www.google.com", "search_url": "https://www.google.com/search?tbm=shop&q={q}",
                   "any_domain": True, "verticals": ["tech", "general", "cars", "moto"]},
        "googlebooks": {"digital": True, "partial": True, "base_url": "https://play.google.com", "search_url": "https://play.google.com/store/search?q={q}&c=books",
                        "any_domain": True, "verticals": ["general"]},
        "etsy": {"base_url": "https://www.etsy.com", "search_url": "https://www.etsy.com/search?q={q}", "verticals": ["general"]},
    }
    out = {}
    for name, cfg in defs.items():
        if key_ok(name):
            cfg = {**common, **cfg, "official_api": name}
            cfg["search_url"] = cfg["search_url"].replace("{cc}", country.lower())
            out[name if name not in ("serpapi", "serper") else f"google_shopping_{name}"] = cfg
    return out
