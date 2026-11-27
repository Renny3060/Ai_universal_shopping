"""Entradas de lojas de informática confirmadas no Chrome e o preço partido (price_dec)."""
import pytest

from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.stores import STORES

NEW = ["pcbox", "pccomponentes", "chip7", "clickfiel", "versus_gamers", "neobyte"]


@pytest.mark.parametrize("key", NEW)
def test_entradas_novas_tem_o_essencial(key):
    cfg = STORES[key]
    assert "{q}" in cfg["search_url"] and cfg["base_url"].startswith("https://")
    assert "tech" in cfg["verticals"]
    if key not in ("chip7", "pccomponentes", "pcbox"):                                   # a Chip7 lê-se pelo JSON-LD, sem seletores
        assert all(cfg.get(k) for k in ("card", "title", "price", "link"))


COOLMOD_HTML = """
<article class="product-card card"><a href="/monitor-aoc-ga"><img src="https://x/y.jpg"></a>
  <p class="card-title">Monitor AOC Gaming 27</p>
  <div class="flex"><p class="card-text line-through price-old-product">219,95 &euro;</p>
  <div class="block"><span class="product_price">159<sup><span class="dec_price">95</span></sup><span class="currency_symbol">&euro;</span></span></div></div>
</article>
<article class="product-card card"><a href="/mini-pc"><img src="https://x/z.jpg"></a>
  <p class="card-title">Mini PC Asus ROG NUC</p>
  <div class="block"><span class="product_price">7.299<sup><span class="dec_price">95</span></sup></span></div>
</article>
"""


COOLMOD_CFG = {"search_url": "https://l.es/?s={q}", "base_url": "https://l.es", "card": ".product-card.card", "title": "p.card-title",
               "price": "span.product_price", "price_dec": "span.dec_price", "link": "a[href]", "image": "img", "country": "ES"}


def test_preco_partido_em_inteiro_e_decimais():
    prices = {p.title: p.price for p in ConfigurableScraper("loja_teste", COOLMOD_CFG)._parse_raw(COOLMOD_HTML)}
    assert prices["Monitor AOC Gaming 27"] == 159.95          # o preço antigo (riscado) não entra
    assert prices["Mini PC Asus ROG NUC"] == 7299.95           # separador de milhares + decimais


def test_sem_price_dec_o_comportamento_nao_muda():
    html = '<div class="c"><a href="/a"><img src="https://x/i.jpg"></a><h3>Item</h3><span class="p">12,50 &euro;</span></div>'
    cfg = {"search_url": "https://l.pt/?q={q}", "base_url": "https://l.pt", "card": "div.c", "title": "h3", "price": "span.p",
           "link": "a[href]", "image": "img", "country": "PT"}
    (item,) = ConfigurableScraper("loja_teste", cfg)._parse_raw(html)
    assert item.price == 12.5


def test_title_extra_junta_marca_e_categoria_ao_titulo():
    html = ('<div class="c"><a href="/p/1"><img src="https://x/i.jpg"></a><div class="t"><a>Alliance</a></div>'
            '<a class="brand">Ozone</a><a class="cat">Teclados</a><span class="p">19,90 &euro;</span></div>')
    cfg = {"search_url": "https://l.es/?q={q}", "base_url": "https://l.es", "card": "div.c", "title": "div.t",
           "title_extra": ["a.brand", "a.cat"], "price": "span.p", "link": "a[href]", "image": "img", "country": "ES"}
    (item,) = ConfigurableScraper("loja_teste", cfg)._parse_raw(html)
    assert item.title == "Alliance Ozone Teclados"


def test_vsgamers_usa_title_extra():
    assert STORES["versus_gamers"]["title_extra"]


def test_titulo_com_entidades_html_e_descodificado():
    from backend.utils.text_normalize import normalize_title
    assert normalize_title("Cherry KC2000 MX Silent RED &#8211; Teclado Mecánico") == "Cherry KC2000 MX Silent RED – Teclado Mecánico"
    assert normalize_title("Tom &amp; Jerry") == "Tom & Jerry"
