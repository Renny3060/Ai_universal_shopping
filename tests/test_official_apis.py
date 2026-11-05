import json

import httpx
import pytest

from backend.agents.group2_search import official_apis as oa
from backend.agents.group2_search.official_apis import (
    OfficialApiScraper, configured, official_stores, parse_bestbuy, parse_ebay,
)

EBAY = {"itemSummaries": [
    {"itemId": "v1|111|0", "title": "Samsung SSD 1TB 970 EVO", "itemWebUrl": "https://www.ebay.de/itm/111?hash=abc",
     "price": {"value": "79.90", "currency": "EUR"}, "image": {"imageUrl": "https://i.ebayimg.com/a.jpg"},
     "condition": "Neu", "seller": {"username": "techshop", "feedbackPercentage": "99.5"},
     "itemLocation": {"country": "DE"}, "shippingOptions": [{"shippingCost": {"value": "4.99", "currency": "EUR"}}]},
    {"itemId": "v1|222|0", "title": "SSD 1TB usado", "itemWebUrl": "https://www.ebay.de/itm/222",
     "price": {"value": "100.00", "currency": "USD"}, "condition": "Used", "seller": {"username": "x", "feedbackPercentage": "80"},
     "shippingOptions": [{"shippingCost": {"value": "11.00", "currency": "USD"}}]},
    {"itemId": "v1|333|0", "title": "Sem preço", "itemWebUrl": "https://www.ebay.de/itm/333", "price": {}},
    {"itemId": "v1|444|0", "title": "Preço zero", "itemWebUrl": "https://www.ebay.de/itm/444", "price": {"value": "0", "currency": "EUR"}}]}

BESTBUY = {"products": [
    {"sku": 6501, "name": "Samsung 980 SSD 1TB", "salePrice": 89.99, "regularPrice": 129.99,
     "url": "https://www.bestbuy.com/site/x/6501.p?skuId=6501&utm=1", "image": "https://pisces.bbystatic.com/a.jpg",
     "condition": "new", "onlineAvailability": True},
    {"sku": 6502, "name": "Open box SSD", "regularPrice": 70.0, "url": "https://www.bestbuy.com/site/y/6502.p", "condition": "Open Box"},
    {"sku": 6503, "name": "Sem preço", "url": "https://www.bestbuy.com/site/z"}]}


def test_parse_ebay_portes_vendedor_e_estado():
    items = oa.parse_ebay(EBAY, "DE")
    assert [i["external_id"] for i in items] == ["v1|111|0", "v1|222|0"]          # sem preço e preço 0 ficam de fora
    first = items[0]
    assert first["price"] == 79.9 and first["shipping"] == 4.99 and first["seller"] == "techshop"
    assert first["seller_rating"] == 4.97 and first["origin"] == "DE" and first["url"] == "https://www.ebay.de/itm/111"
    assert first["condition"] == "new" and items[1]["condition"] == "used" and items[1]["origin"] == "DE"


def test_parse_bestbuy():
    items = parse_bestbuy(BESTBUY)
    assert [i["external_id"] for i in items] == ["6501", "6502"]
    assert items[0]["price"] == 89.99 and items[0]["url"] == "https://www.bestbuy.com/site/x/6501.p"
    assert items[1]["price"] == 70.0 and items[1]["condition"] == "refurbished" and items[0]["currency"] == "USD"


@pytest.mark.parametrize("text,expected", [("New", "new"), ("Manufacturer refurbished", "refurbished"), ("Open Box", "refurbished"),
                                           ("Used", "used"), ("Pre-Owned", "used"), ("Certified - Refurbished", "refurbished"),
                                           (None, "new"), ("", "new")])
def test_condicoes(text, expected):
    assert oa._condition(text) == expected


def test_parsers_com_respostas_vazias_ou_estranhas():
    assert parse_ebay({}, "US") == [] and parse_ebay({"itemSummaries": None}, "US") == []
    assert parse_bestbuy({}) == [] and parse_bestbuy({"products": [{"name": "x"}]}) == []


# ---------- sem chaves nada aparece ----------
def test_sem_chaves_nao_ha_lojas_oficiais(monkeypatch):
    for k in ("ebay_client_id", "ebay_client_secret", "bestbuy_api_key"):
        monkeypatch.setattr(oa.settings, k, "")
    for k in ("serpapi_key", "serper_key", "google_books_api_key", "etsy_api_key"):
        monkeypatch.setattr(oa.settings, k, "")
    assert set(official_stores()) == {"steam", "gog", "cheapshark", "itunes"}      # só as que não precisam de chave
    assert not configured("ebay") and not configured("bestbuy") and not configured("serpapi") and configured("steam")


def test_com_chaves_aparecem_as_lojas(monkeypatch):
    monkeypatch.setattr(oa.settings, "ebay_client_id", "id")
    monkeypatch.setattr(oa.settings, "ebay_client_secret", "secret")
    monkeypatch.setattr(oa.settings, "bestbuy_api_key", "key")
    stores = official_stores()
    assert set(stores) >= set(oa.EBAY_MARKETS) | {"bestbuy_api", "steam"}
    assert stores["ebay_de"]["base_url"] == "https://www.ebay.de" and stores["ebay_de"]["currency"] == "EUR"
    assert stores["ebay_us"]["currency"] == "USD" and stores["ebay_gb"]["base_url"] == "https://www.ebay.co.uk"
    assert stores["bestbuy_api"]["region"] == "NON_EU"
    assert "{q}" in stores["ebay_us"]["search_url"]                       # ligação direta para o utilizador


def test_ebay_so_com_id_e_segredo(monkeypatch):
    monkeypatch.setattr(oa.settings, "ebay_client_id", "id")
    monkeypatch.setattr(oa.settings, "ebay_client_secret", "")
    assert not configured("ebay")


# ---------- scraper com API simulada ----------
@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(oa.settings, "ebay_client_id", "id")
    monkeypatch.setattr(oa.settings, "ebay_client_secret", "secret")
    monkeypatch.setattr(oa.settings, "bestbuy_api_key", "key")
    monkeypatch.setattr(oa, "get_cached", lambda k: None)
    monkeypatch.setattr(oa, "set_cached", lambda *a, **k: None)
    oa._token.update(value=None, expires=0.0)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "oauth2/token" in str(request.url):
            return httpx.Response(200, json={"access_token": "TOKEN123", "expires_in": 7200})
        if "ebay.com/buy/browse" in str(request.url):
            return httpx.Response(200, json=EBAY)
        if "api.bestbuy.com" in str(request.url):
            return httpx.Response(200, json=BESTBUY)
        return httpx.Response(404)
    OfficialApiScraper.transport = httpx.MockTransport(handler)
    yield seen
    OfficialApiScraper.transport = None


def test_ebay_pede_token_e_pesquisa_com_o_mercado_certo(api):
    stores = official_stores()
    items = OfficialApiScraper("ebay_de", stores["ebay_de"]).search("ssd 1tb")
    search = [r for r in api if "browse" in str(r.url)][0]
    assert search.headers["Authorization"] == "Bearer TOKEN123" and search.headers["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_DE"
    assert dict(search.url.params)["q"] == "ssd 1tb"
    token_req = [r for r in api if "oauth2/token" in str(r.url)][0]
    assert token_req.headers["Authorization"].startswith("Basic ")
    assert [i.external_id for i in items] == ["v1|111|0", "v1|222|0"]
    assert items[0].price == 79.9 and items[0].shipping == 4.99 and items[0].seller_rating == 4.97 and items[0].currency == "EUR"


def test_ebay_converte_moeda_e_portes_com_a_mesma_taxa(api):
    items = OfficialApiScraper("ebay_de", official_stores()["ebay_de"]).search("ssd")
    usd = items[1]
    rate = 100.0 / usd.price
    assert usd.currency == "EUR" and usd.original_currency == "USD" and usd.original_price == 100.0
    assert usd.shipping == pytest.approx(11.0 / rate, abs=0.01)


def test_token_e_reutilizado(api):
    s = OfficialApiScraper("ebay_de", official_stores()["ebay_de"])
    s.search("ssd")
    s.search("nvme")
    assert len([r for r in api if "oauth2/token" in str(r.url)]) == 1


def test_bestbuy(api):
    items = OfficialApiScraper("bestbuy_api", official_stores()["bestbuy_api"]).search("ssd 1tb")
    req = [r for r in api if "api.bestbuy.com" in str(r.url)][0]
    assert "search=ssd&search=1tb" in str(req.url) and req.url.params["apiKey"] == "key"
    assert [i.external_id for i in items] == ["6501", "6502"] and items[0].original_currency == "USD"
    assert items[1].condition == "refurbished"


def test_bestbuy_recusa_caracteres_perigosos_no_termo(api):
    s = OfficialApiScraper("bestbuy_api", official_stores()["bestbuy_api"])
    assert s.search("&&(){}") == []
    assert not [r for r in api if "api.bestbuy.com" in str(r.url)]


def test_erro_da_api_levanta_para_a_loja_ficar_marcada(monkeypatch, api):
    OfficialApiScraper.transport = httpx.MockTransport(lambda r: httpx.Response(401, json={}) if "oauth2" in str(r.url) else httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        OfficialApiScraper("ebay_de", official_stores()["ebay_de"]).search("ssd")


def test_agregador_usa_a_api_oficial_e_nao_o_scraper_html(monkeypatch, api):
    from backend.agents.group2_search import aggregator
    monkeypatch.setitem(aggregator.STORES, "ebay_de", official_stores()["ebay_de"])
    monkeypatch.setattr(aggregator, "ConfigurableScraper", lambda *a, **k: pytest.fail("scraper HTML usado numa API oficial"))
    res, errors = aggregator.search_all("ssd 1tb", stores=["ebay_de"], save=False, use_cache=False, time_budget=None)
    assert {r.store for r in res} == {"ebay_de"} and not errors
