"""APIs OFICIAIS de lojas e marketplaces (eBay Browse API, Best Buy Products API).

É a forma legítima de cobrir lojas grandes que bloqueiam scraping: a própria loja disponibiliza uma API gratuita
para programadores, com chave. Sem chave no .env, estas lojas simplesmente não aparecem (nada falha).
Vantagens sobre o scraping: portes, estado do artigo e reputação do vendedor vêm estruturados, sem HTML.

Chaves (no .env, que nunca vai para o Git):
  EBAY_CLIENT_ID / EBAY_CLIENT_SECRET   -> https://developer.ebay.com (conta gratuita, "Application Keys", Production)
  BESTBUY_API_KEY                       -> https://developer.bestbuy.com (gratuito)"""
import base64
import math
import threading
import time
from typing import Any, Optional

import httpx
from loguru import logger

from backend.agents.group2_search import public_apis
from backend.agents.group2_search.base_scraper import BaseScraper
from backend.config import settings
from backend.schemas.product import ProductResult
from backend.services import currency as fx
from backend.services.limits import api_budget
from backend.services.cache import get_cached, make_key, set_cached

EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
BESTBUY_URL = "https://api.bestbuy.com/v1/products"
TIMEOUT = 12.0
PAID_PROVIDERS = frozenset({"ebay", "bestbuy", "serpapi", "serper", "googlebooks", "etsy"})   # com chave e quota

# Mercados do eBay: chave da loja -> (marketplace, país). O eBay não tem mercado português: usa-se o espanhol/alemão.
EBAY_MARKETS = {
    "ebay_us": ("EBAY_US", "US"), "ebay_gb": ("EBAY_GB", "GB"), "ebay_de": ("EBAY_DE", "DE"),
    "ebay_es": ("EBAY_ES", "ES"), "ebay_fr": ("EBAY_FR", "FR"), "ebay_it": ("EBAY_IT", "IT"),
}
CONDITIONS = {"new": "new", "new with tags": "new", "new without tags": "new", "new with defects": "used",
              "manufacturer refurbished": "refurbished", "seller refurbished": "refurbished", "certified refurbished": "refurbished",
              "excellent - refurbished": "refurbished", "very good - refurbished": "refurbished", "good - refurbished": "refurbished",
              "open box": "refurbished", "used": "used", "pre-owned": "used", "for parts or not working": "used"}

_token: dict[str, Any] = {"value": None, "expires": 0.0}
_token_lock = threading.Lock()


def configured(provider: str) -> bool:
    if provider == "ebay":
        return bool(settings.ebay_client_id and settings.ebay_client_secret)
    if provider == "bestbuy":
        return bool(settings.bestbuy_api_key)
    return public_apis.key_ok(provider)


def _condition(text: Optional[str]) -> str:
    c = (text or "").strip().lower()
    if c in CONDITIONS:
        return CONDITIONS[c]
    if "refurb" in c or "open box" in c:
        return "refurbished"
    if "used" in c or "pre-owned" in c:
        return "used"
    return "new"


def _ebay_token(client: httpx.Client) -> str:
    with _token_lock:
        if _token["value"] and time.time() < _token["expires"] - 60:
            return _token["value"]
        basic = base64.b64encode(f"{settings.ebay_client_id}:{settings.ebay_client_secret}".encode()).decode()
        r = client.post(EBAY_TOKEN_URL, headers={"Authorization": f"Basic {basic}",
                                                 "Content-Type": "application/x-www-form-urlencoded"},
                        data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"})
        r.raise_for_status()
        data = r.json()
        _token["value"], _token["expires"] = data["access_token"], time.time() + int(data.get("expires_in", 7200))
        return _token["value"]


@public_apis.dict_only
def parse_ebay(data: dict, country: str) -> list[dict]:
    """itemSummaries -> produtos (com portes e reputação do vendedor quando o eBay os dá)."""
    out = []
    for it in data.get("itemSummaries") or []:
        price = it.get("price") or {}
        try:
            value = float(price.get("value"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value) or value <= 0 or not it.get("title") or not it.get("itemWebUrl"):
            continue
        ship = None
        opts = it.get("shippingOptions") or []
        if opts and isinstance(opts[0].get("shippingCost"), dict):
            try:
                ship = float(opts[0]["shippingCost"]["value"])
            except (TypeError, ValueError, KeyError):
                ship = None
            if ship is not None and (not math.isfinite(ship) or ship < 0):
                ship = None
        seller = it.get("seller") or {}
        try:
            stars = round(float(seller.get("feedbackPercentage")) / 20, 2)         # 98,5% -> 4,93 estrelas
        except (TypeError, ValueError):
            stars = None
        out.append({
            "external_id": str(it.get("itemId") or it["itemWebUrl"]), "title": it["title"], "url": it["itemWebUrl"].split("?", 1)[0],
            "price": value, "currency": price.get("currency"), "image": (it.get("image") or {}).get("imageUrl"),
            "condition": _condition(it.get("condition")), "shipping": ship, "seller": seller.get("username"),
            "seller_rating": stars, "origin": (it.get("itemLocation") or {}).get("country") or country,
        })
    return out


@public_apis.dict_only
def parse_bestbuy(data: dict) -> list[dict]:
    out = []
    products = data.get("products") if isinstance(data, dict) else None
    for p in products if isinstance(products, list) else []:
        if not isinstance(p, dict):
            continue
        price = p.get("salePrice") or p.get("regularPrice")
        if not (p.get("name") and p.get("url") and isinstance(price, (int, float)) and price > 0):
            continue
        out.append({
            "external_id": str(p.get("sku")), "title": p["name"], "url": p["url"].split("?", 1)[0], "price": float(price),
            "currency": "USD", "image": p.get("image"), "condition": _condition(p.get("condition")),
            "shipping": None, "seller": "Best Buy", "seller_rating": None, "origin": "US",
        })
    return out


class OfficialApiScraper(BaseScraper):
    """Pesquisa por API oficial, com a mesma interface dos scrapers (search -> ProductResult em EUR)."""

    transport: Optional[httpx.BaseTransport] = None     # testes injetam um transporte falso

    def __init__(self, store: str, config: dict):
        self.store, self.cfg = store, config
        self.country = config.get("country", "US")

    def _call(self, keywords: str) -> list[dict]:
        provider = self.cfg["official_api"]
        with httpx.Client(timeout=TIMEOUT, transport=self.transport, headers={"User-Agent": "UniversalAIShopping/0.3 (personal price comparison)"}) as client:
            if provider in public_apis.CALLS:
                return public_apis.CALLS[provider](client, keywords, self.cfg)
            if provider == "ebay":
                marketplace, country = EBAY_MARKETS[self.store][0], self.country
                r = client.get(EBAY_SEARCH_URL, params={"q": keywords, "limit": "50"}, headers={
                    "Authorization": f"Bearer {_ebay_token(client)}", "X-EBAY-C-MARKETPLACE-ID": marketplace})
                r.raise_for_status()
                return parse_ebay(r.json(), country)
            if provider == "bestbuy":
                query = "&".join(f"search={w}" for w in keywords.split() if w.isalnum())
                if not query:
                    return []
                r = client.get(f"{BESTBUY_URL}({query})", params={
                    "apiKey": settings.bestbuy_api_key, "format": "json", "pageSize": "50",
                    "show": "sku,name,salePrice,regularPrice,url,image,condition,onlineAvailability"})
                r.raise_for_status()
                return parse_bestbuy(r.json())
        raise ValueError(f"API oficial desconhecida: {provider}")

    def search(self, keywords: str, use_cache: bool = True, debug: bool = False, max_pages: int = 1) -> list[ProductResult]:
        key = make_key(self.store, keywords)
        if use_cache:
            cached = get_cached(key)
            if cached is not None:
                return [ProductResult(**i) for i in cached["items"]]
        provider = self.cfg.get("official_api")
        if provider in PAID_PROVIDERS:                       # o pedido gasta quota: respeita o limite diário (levanta BudgetExceeded)
            api_budget.consume(provider, settings.paid_api_daily_limit)
        try:
            raw = self._call(keywords)
        except httpx.HTTPStatusError as e:
            logger.warning(f"{self.store}: API recusou ({e.response.status_code})")
            # A mensagem original traz o URL completo, com a chave (api_key=, apiKey=, key=): iria para os erros mostrados ao utilizador.
            raise httpx.HTTPStatusError(f"HTTP {e.response.status_code} de {e.request.url.host}",
                                        request=e.request, response=e.response) from None
        items: list[ProductResult] = []
        default_cur = self.cfg.get("currency", "EUR")
        table = fx.get_rates() if any((r["currency"] or default_cur).upper() != "EUR" for r in raw) else None
        for r in raw:
            cur = (r["currency"] or default_cur).upper()
            price, ship, original = r["price"], r["shipping"], None
            if cur != "EUR":
                conv = fx.to_eur(price, cur, table)
                if conv is None:
                    continue
                rate = conv[1]
                original = (price, cur)
                price = conv[0]
                ship = round(ship / rate, 2) if ship is not None else None
            items.append(ProductResult(
                store=self.store, external_id=r["external_id"], title=r["title"], url=r["url"], price=price, currency="EUR",
                image_url=r["image"], shipping=ship, seller_name=r["seller"], seller_rating=r["seller_rating"],
                origin_country=r["origin"], condition=r["condition"],
                original_price=original[0] if original else None, original_currency=original[1] if original else None))
        if items:
            set_cached(key, self.store, {"items": [i.model_dump() for i in items]})
        return items


EBAY_DOMAINS = {"US": "ebay.com", "GB": "ebay.co.uk", "DE": "ebay.de", "ES": "ebay.es", "FR": "ebay.fr", "IT": "ebay.it"}
EBAY_CURRENCY = {"US": "USD", "GB": "GBP"}          # os outros mercados são em EUR


def official_stores() -> dict[str, dict]:
    """Lojas de APIs oficiais para as quais há chave configurada."""
    stores: dict[str, dict] = {}
    if configured("ebay"):
        for key, (_, country) in EBAY_MARKETS.items():
            domain = EBAY_DOMAINS[country]
            stores[key] = {
                "official_api": "ebay", "base_url": f"https://www.{domain}", "search_url": f"https://www.{domain}/sch/i.html?_nkw={{q}}",
                "country": country, "verticals": ["tech", "general", "cars", "moto"],
                "region": "NON_EU" if country in ("US", "GB") else "EU", "currency": EBAY_CURRENCY.get(country, "EUR"),
            }
    if configured("bestbuy"):
        stores["bestbuy_api"] = {
            "official_api": "bestbuy", "base_url": "https://www.bestbuy.com",
            "search_url": "https://www.bestbuy.com/site/searchpage.jsp?st={q}", "country": "US",
            "verticals": ["tech", "general"], "region": "NON_EU", "currency": "USD", "own_seller_names": ["Best Buy"],
        }
    stores.update(public_apis.stores())           # Steam, GOG, CheapShark, iTunes (sem chave) e os que têm chave
    return stores
