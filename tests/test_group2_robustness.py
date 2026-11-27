"""Auditoria do Grupo 2: respostas hostis, preços NaN/Infinity, URLs perigosos, fuga de chaves, prazos."""
import json
import time

import httpx
import pytest

from backend.agents.group2_search import browser, http_fetch, jsonld, platform_apis, public_apis
from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.embedded_json import extract_embedded_products
from backend.agents.group2_search.html_scripts import script_blocks
from backend.agents.group2_search.official_apis import OfficialApiScraper, official_stores
from backend.agents.group2_search.product_page import read_product_page
from backend.agents.group2_search.search_discovery import template_from_jsonld


def _ld(price, url="/p/1"):
    data = {"@type": "Product", "name": "Produto X", "url": url, "offers": {"@type": "Offer", "price": price, "priceCurrency": "EUR"}}
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


# ---------- preços não finitos ----------
@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_jsonld_rejeita_preco_nao_finito(literal):
    html = '<script type="application/ld+json">{"@type":"Product","name":"X","url":"/p","offers":{"price":%s}}</script>' % literal
    assert jsonld.extract_products(html, "https://s.test") == []


def test_jsonld_rejeita_preco_booleano_e_url_javascript():
    assert jsonld.extract_products(_ld(True), "https://s.test") == []
    assert jsonld.extract_products(_ld(9.9, "javascript:alert(1)"), "https://s.test") == []
    assert jsonld.extract_products(_ld(9.9), "https://s.test")[0]["url"] == "https://s.test/p/1"


def test_json_embebido_rejeita_infinito_e_urls_perigosos():
    items = ",".join('{"name":"Produto %d","price":%s,"url":"%s"}' % (n, p, u) for n, p, u in [
        (1, "Infinity", "/a"), (2, "5.5", "JavaScript:void(0)"), (3, "5.5", " data:text/html,x"),
        (4, "5.5", "/ok4"), (5, "6.5", "/ok5"), (6, "7.5", "/ok6")])
    html = f'<script type="application/json">{{"items":[{items}]}}</script>'
    got = extract_embedded_products(html, "https://s.test")
    assert [p["url"] for p in got] == ["https://s.test/ok4", "https://s.test/ok5", "https://s.test/ok6"]


def test_conector_de_plataforma_rejeita_infinito_e_url_perigoso():
    assert platform_apis._item("Produto", "/p", float("inf"), "https://s.test") is None
    assert platform_apis._item("Produto", "javascript:alert(1)", 5.0, "https://s.test") is None
    it = platform_apis._item("Produto", "/p", 5.0, "https://s.test", image="javascript:x")
    assert it["url"] == "https://s.test/p" and it["image"] is None


def test_apis_publicas_rejeitam_nan_e_entradas_que_nao_sao_objetos():
    assert public_apis._item(1, "Jogo", "https://x.test/1", float("nan"), "EUR") is None
    assert public_apis._item(1, "Jogo", "https://x.test/1", "inf", "EUR") is None
    # elementos que não são objetos não deitam abaixo o resto da resposta
    assert public_apis.parse_cheapshark([1, "x", None, {"gameID": 1, "external": "Jogo", "cheapest": "5.0", "cheapestDealID": "d"}])[0]["price"] == 5.0
    assert len(public_apis.parse_gog({"products": ["x", {"id": 1, "title": "G", "storeLink": "https://g.test/1",
                                                          "price": {"finalMoney": {"amount": "3", "currency": "EUR"}}}]}, "PT")) == 1
    assert public_apis.parse_itunes({"results": [None, 3]}, "PT") == []
    assert public_apis.parse_steam({"items": [{"id": 1, "name": "Jogo", "price": [1]}]}, "PT") == []


def test_pagina_de_produto_ignora_infinito_e_json_hostil():
    html = '<script type="application/ld+json">{"@type":"Product","offers":{"price":Infinity,"shippingDetails":{"shippingRate":{"value":NaN}}}}</script>' + "x" * 50
    facts = read_product_page(html)
    assert facts.price is None and facts.shipping is None
    deep = '<script type="application/ld+json">' + "[" * 5000 + "]" * 5000 + "</script>"
    assert read_product_page(deep).price is None          # não rebenta com RecursionError


def test_descoberta_de_pesquisa_ignora_jsonld_hostil():
    deep = '<script type="application/ld+json">' + "[" * 5000 + "]" * 5000 + "</script>"
    assert template_from_jsonld(deep, "https://s.test") is None


# ---------- cartões CSS ----------
def test_cartao_css_ignora_links_javascript_e_precos_absurdos():
    cfg = {"search_url": "https://s.test/s?q={q}", "base_url": "https://s.test", "card": "div.c", "title": "h3", "price": ".p", "link": "a"}
    html = ('<div class="c"><h3>Bom produto</h3><span class="p">10,00 €</span><a href="/ok">x</a></div>'
            '<div class="c"><h3>Mau link</h3><span class="p">10,00 €</span><a href="javascript:void(0)">x</a></div>'
            '<div class="c"><h3>Mailto</h3><span class="p">10,00 €</span><a href="mailto:a@b.c">x</a></div>')
    got = ConfigurableScraper("t", cfg).parse(html)
    assert [i.url for i in got] == ["https://s.test/ok"]


# ---------- script_blocks ----------
def test_script_blocks_sem_fecho_nao_e_quadratico():
    html = "<script>a</script>" + "<script>" * 40000          # 40 mil aberturas sem fecho
    t0 = time.perf_counter()
    blocks = list(script_blocks(html))
    assert blocks == [("", "a")]
    assert time.perf_counter() - t0 < 2.0


def test_script_blocks_normal():
    html = '<SCRIPT type="application/json">{"a":1}</SCRIPT ><p>x</p><script id="b">y</script>'
    assert list(script_blocks(html)) == [(' type="application/json"', '{"a":1}'), (' id="b"', "y")]


# ---------- fetch_http ----------
def test_fetch_http_charset_inventado_nao_rebenta(monkeypatch):
    body = "<html><body>" + "olá " * 600 + "</body></html>"
    handler = lambda r: httpx.Response(200, content=body.encode(), headers={"content-type": "text/html; charset=nao-existe"})
    monkeypatch.setattr(http_fetch, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    assert "olá" in http_fetch.fetch_http("https://shop.test/s")


def test_fetch_http_corta_resposta_que_pinga_devagar(monkeypatch):
    class Slow(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(50):
                time.sleep(0.05)
                yield b"x" * 10
    handler = lambda r: httpx.Response(200, stream=Slow(), headers={"content-type": "text/html"})
    monkeypatch.setattr(http_fetch, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    clock = iter([0.0] + [100.0] * 100)                           # o 2.º relógio já passou o prazo
    monkeypatch.setattr(http_fetch.time, "monotonic", lambda: next(clock))
    with pytest.raises(http_fetch.HttpFetchError, match="lenta"):
        http_fetch.fetch_http("https://shop.test/s", timeout=1.0)


# ---------- API oficial: a chave não pode sair nos erros ----------
def test_erro_http_da_api_nao_revela_a_chave(monkeypatch):
    from backend.config import settings
    monkeypatch.setattr(settings, "serpapi_key", "SEGREDO123")
    cfg = public_apis.stores()["google_shopping_serpapi"]
    OfficialApiScraper.transport = httpx.MockTransport(lambda r: httpx.Response(429))
    try:
        with pytest.raises(httpx.HTTPStatusError) as exc:
            OfficialApiScraper("google_shopping_serpapi", cfg).search("ssd", use_cache=False)
    finally:
        OfficialApiScraper.transport = None
    assert "SEGREDO123" not in str(exc.value) and "429" in str(exc.value)


# ---------- browser ----------
def test_browser_recusa_esquemas_que_nao_sao_http():
    for url in ("file:///etc/passwd", "javascript:alert(1)", "chrome://settings"):
        with pytest.raises(browser.BlockedPage):
            browser.fetch_html(url)
