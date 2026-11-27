import json

import pytest

from backend.agents.group2_search import base_scraper, platform_apis as pa
from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.http_fetch import HttpFetchError
from backend.agents.group2_search.probe import ACTIVE, NO_SEARCH, probe_site

BASE = "https://loja.example"

SHOPIFY = {"resources": {"results": {"products": [
    {"id": 1, "title": "Allbirds Tree Runner", "handle": "tree-runner", "url": "/products/tree-runner?_pos=1&_sid=abc&_ss=r",
     "price": "98.00", "image": "https://cdn.shopify.com/a.jpg", "available": True},
    {"id": 2, "title": "Wool Runner Mizzle", "handle": "wool", "url": "/products/wool?_pos=2", "price": "125.00",
     "image": "https://cdn.shopify.com/b.jpg", "available": False},
    {"id": 3, "title": "Sem preço", "url": "/products/x", "price": "0.00"}]}}}

WOO = [{"id": 10, "name": "Camisola Azul", "permalink": "https://loja.example/produto/camisola-azul/",
        "prices": {"price": "2999", "currency_code": "EUR", "currency_minor_unit": 2},
        "images": [{"src": "https://loja.example/a.jpg"}], "is_in_stock": True},
       {"id": 11, "name": "Camisola Verde", "permalink": "/produto/verde/",
        "prices": {"price": "3500", "currency_code": "USD", "currency_minor_unit": 2}, "images": [], "is_in_stock": False},
       {"id": 12, "name": "Sem preço", "permalink": "/x", "prices": {}}]

PRESTA = {"products": [
    {"id_product": "5", "name": "Auriculares BT", "url": "https://loja.example/auriculares-5.html", "price_amount": 49.9,
     "cover": {"bySize": {"home_default": {"url": "https://loja.example/img/5.jpg"}}}, "quantity": 3},
    {"id_product": "6", "name": "Auriculares Pro", "link": "/auriculares-6.html", "price": "89,90 €", "quantity": 0}]}

VTEX = [{"productId": "100", "productName": "Tenis Corrida", "link": "https://loja.example/tenis-corrida/p",
         "items": [{"images": [{"imageUrl": "https://loja.example/t.jpg"}],
                    "sellers": [{"commertialOffer": {"Price": 299.9, "AvailableQuantity": 10}}]}]},
        {"productId": "101", "productName": "Tenis Esgotado", "link": "/tenis-esgotado/p",
         "items": [{"sellers": [{"commertialOffer": {"Price": 199.0, "AvailableQuantity": 0}}]}]},
        {"productId": "102", "productName": "Partido", "items": []}]

MAGENTO = {"data": {"products": {"items": [
    {"name": "Monitor 27", "sku": "M27", "canonical_url": "https://loja.example/monitor-27.html", "stock_status": "IN_STOCK",
     "small_image": {"url": "https://loja.example/m.jpg"}, "price_range": {"minimum_price": {"final_price": {"value": 199.0, "currency": "EUR"}}}},
    {"name": "Monitor 32", "sku": "M32", "url_key": "monitor-32", "url_suffix": ".html", "stock_status": "OUT_OF_STOCK",
     "price_range": {"minimum_price": {"final_price": {"value": 349.0, "currency": "EUR"}}}}]}}}


def titles(items):
    return [i["title"] for i in items]


def test_shopify():
    items = pa.parse_shopify(SHOPIFY, BASE)
    assert titles(items) == ["Allbirds Tree Runner", "Wool Runner Mizzle"]          # sem preço fica de fora
    assert items[0]["url"] == BASE + "/products/tree-runner" and items[0]["price"] == 98.0       # sem ?_pos=...
    assert items[0]["in_stock"] is True and items[1]["in_stock"] is False and items[0]["external_id"] == "1"


def test_woocommerce_precos_em_unidades_menores():
    items = pa.parse_woocommerce(WOO, BASE)
    assert titles(items) == ["Camisola Azul", "Camisola Verde"]
    assert items[0]["price"] == 29.99 and items[0]["currency"] == "EUR" and items[1]["currency"] == "USD"
    assert items[1]["url"] == BASE + "/produto/verde/" and items[1]["in_stock"] is False


def test_woocommerce_unidade_menor_zero_casas():
    p = [{"id": 1, "name": "Item JPY", "permalink": "/i", "prices": {"price": "1500", "currency_code": "JPY", "currency_minor_unit": 0}}]
    assert pa.parse_woocommerce(p, BASE)[0]["price"] == 1500.0


def test_prestashop():
    items = pa.parse_prestashop(PRESTA, BASE)
    assert titles(items) == ["Auriculares BT", "Auriculares Pro"]
    assert items[0]["price"] == 49.9 and items[0]["image"] == "https://loja.example/img/5.jpg"
    assert items[1]["price"] == 89.9 and items[1]["url"] == BASE + "/auriculares-6.html" and items[1]["in_stock"] is False


def test_vtex():
    items = pa.parse_vtex(VTEX, BASE)
    assert titles(items) == ["Tenis Corrida", "Tenis Esgotado"]
    assert items[0]["price"] == 299.9 and items[0]["in_stock"] is True and items[1]["in_stock"] is False


def test_magento():
    items = pa.parse_magento(MAGENTO, BASE)
    assert titles(items) == ["Monitor 27", "Monitor 32"]
    assert items[0]["currency"] == "EUR" and items[1]["url"] == BASE + "/monitor-32.html" and items[1]["in_stock"] is False


@pytest.mark.parametrize("platform", pa.ORDER)
def test_resposta_invalida_nao_rebenta(platform):
    for bad in ["", "nao e json", "null", "[]", "{}", '{"products": 5}', "[1, 2]", json.dumps({"data": {"products": None}})]:
        assert pa.parse_response(platform, bad, BASE) == []


def test_urls_dos_endpoints():
    assert pa.api_url("shopify", BASE + "/", "tenis corrida").startswith(BASE + "/search/suggest.json?q=tenis+corrida&")
    assert pa.api_url("woocommerce", BASE, "ssd 1tb") == BASE + "/wp-json/wc/store/v1/products?search=ssd+1tb&per_page=40"
    assert "graphql?query=" in pa.api_url("magento", BASE, 'ssd "1tb"') and '"' not in pa.api_url("magento", BASE, 'ssd "1tb"')
    assert pa.html_search_template("woocommerce", BASE + "/") == BASE + "/?s={q}&post_type=product"


def _fake(responses):
    asked = []

    def fetch(url, headers):
        asked.append(url)
        for key, text in responses.items():
            if key in url:
                return text if isinstance(text, str) else json.dumps(text)
        raise HttpFetchError("HTTP 404", 404)
    return fetch, asked


def test_discover_api_encontra_a_plataforma_certa_e_pela_ordem():
    fetch, asked = _fake({"/wp-json/wc/store/v1": WOO[:2]})
    name, items = pa.discover_api(BASE, "camisola", fetch, lambda its: len(its), min_products=2)
    assert name == "woocommerce" and len(items) == 2
    assert "suggest.json" in asked[0] and "wp-json" in asked[1]              # shopify tentada antes e falhou


def test_discover_api_exige_produtos_relevantes():
    fetch, _ = _fake({"suggest.json": SHOPIFY})
    assert pa.discover_api(BASE, "tenis", fetch, lambda its: 0)[0] is None          # nenhum relevante: não atribui plataforma
    assert pa.discover_api(BASE, "tenis", fetch, lambda its: len(its), min_products=3)[0] is None   # só 2 produtos


def test_discover_api_sem_nada():
    fetch, asked = _fake({})
    assert pa.discover_api(BASE, "x", fetch, lambda its: 99) == (None, [])
    assert len(asked) == len(pa.ORDER)


# ---------- scraper em modo API ----------
@pytest.fixture
def api_scraper(monkeypatch):
    monkeypatch.setattr(base_scraper, "HTTP_FIRST", True)
    monkeypatch.setattr(base_scraper, "get_cached", lambda k: None)
    monkeypatch.setattr(base_scraper, "set_cached", lambda *a, **k: None)
    seen = {}

    def fake_http(url, country, headers=None):
        seen.update(url=url, headers=headers)
        return json.dumps(WOO)
    monkeypatch.setattr(base_scraper, "fetch_http", fake_http)
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: pytest.fail("browser não devia ser usado em modo API"))
    cfg = {"api": "woocommerce", "base_url": BASE, "search_url": BASE + "/?s={q}", "country": "ES", "currency": "EUR"}
    return ConfigurableScraper("loja_woo", cfg), seen


def test_scraper_api_usa_endpoint_json_e_cabecalhos(api_scraper):
    scraper, seen = api_scraper
    items = scraper.search("camisola")
    assert seen["url"].startswith(BASE + "/wp-json/wc/store/v1/products?search=camisola")
    assert seen["headers"]["Accept"].startswith("application/json")
    assert [i.title for i in items] == ["Camisola Azul", "Camisola Verde"]
    usd = [i for i in items if i.original_currency == "USD"]
    assert usd and usd[0].currency == "EUR" and usd[0].price != 35.0          # convertido para EUR


def test_scraper_api_nunca_cai_no_browser_quando_falha(monkeypatch, api_scraper):
    scraper, _ = api_scraper

    def boom(url, country, headers=None):
        raise HttpFetchError("HTTP 403", 403)
    monkeypatch.setattr(base_scraper, "fetch_http", boom)
    assert scraper.search("camisola") == []


def test_prestashop_envia_cabecalho_ajax():
    assert pa.PLATFORMS["prestashop"].headers["X-Requested-With"] == "XMLHttpRequest"


# ---------- sondador ----------
def _http_with(responses):
    def http(url, country="PT", timeout=None, headers=None):
        for key, text in responses.items():
            if key in url:
                return text if isinstance(text, str) else json.dumps(text)
        raise HttpFetchError("HTTP 404", 404)
    return http


def test_sondador_ativa_loja_shopify_por_api():
    r = probe_site("Loja", BASE, "US", "Moda e calçado", term="runner", http=_http_with({"suggest.json": {
        "resources": {"results": {"products": [
            {"id": i, "title": f"Tree Runner {i}", "url": f"/products/r{i}", "price": "98.00", "available": True} for i in range(4)]}}}}))
    assert r.state == ACTIVE and r.how == "API shopify" and r.mode == "http"
    assert r.cfg["api"] == "shopify" and r.cfg["fetch"] == "http" and r.cfg["currency"] == "USD" and r.cfg["region"] == "NON_EU"
    assert r.cfg["search_url"] == BASE + "/search?q={q}&type=product"


def test_sondador_woo_em_loja_sem_pesquisa_html():
    woo = [{"id": i, "name": f"SSD Kingston {i}", "permalink": f"/p/{i}", "prices": {"price": "5990", "currency_code": "EUR", "currency_minor_unit": 2}}
           for i in range(5)]
    r = probe_site("Loja", BASE, "PT", "Hardware e Informática", http=_http_with({"/wp-json/wc/store/v1": woo}))
    assert r.state == ACTIVE and r.cfg["api"] == "woocommerce" and r.n_products == 5


def test_apis_only_nao_faz_descoberta_html():
    r = probe_site("Loja", BASE, "PT", "Hardware", http=_http_with({}), apis_only=True)
    assert r.state == NO_SEARCH and "conector" in r.detail


def test_api_com_resultados_irrelevantes_nao_ativa():
    woo = [{"id": i, "name": f"Cadeira {i}", "permalink": f"/p/{i}", "prices": {"price": "5990", "currency_code": "EUR", "currency_minor_unit": 2}}
           for i in range(5)]
    r = probe_site("Loja", BASE, "PT", "Hardware", term="ssd 1tb", http=_http_with({"/wp-json/wc/store/v1": woo}), apis_only=True)
    assert r.state == NO_SEARCH


VTEX_IS = {"products": [
    {"productName": "Ténis Corrida Pro", "linkText": "tenis-corrida-pro", "productId": "11",
     "items": [{"images": [{"imageUrl": "https://img/x.jpg"}],
                "sellers": [{"commertialOffer": {"Price": 59.9, "AvailableQuantity": 3}}]}]},
    {"productName": "Ténis Trail", "link": "/tenis-trail/p", "productId": "12",
     "priceRange": {"sellingPrice": {"lowPrice": 79.0}}, "items": []},
]}


def test_vtex_intelligent_search():
    items = pa.parse_vtex_is(VTEX_IS, BASE)
    assert titles(items) == ["Ténis Corrida Pro", "Ténis Trail"]
    assert items[0]["url"] == BASE + "/tenis-corrida-pro/p" and items[0]["price"] == 59.9
    assert items[1]["price"] == 79.0


def test_woocommerce_antigo_usa_o_mesmo_formato():
    assert pa.parse_response("woocommerce_legacy", WOO, BASE) == pa.parse_woocommerce(WOO, BASE)
    assert pa.api_url("woocommerce_legacy", BASE, "ssd").startswith(BASE + "/wp-json/wc/store/products?search=ssd")
