"""Seletores das lojas Caparica Peles e EscapeShoes (WooCommerce), com excertos do HTML real de 2026-12-02."""
from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.stores import STORES

CAPARICA = """
<ul><li class="product type-product post-1"><a class="woocommerce-LoopProduct-link" href="https://caparicapeles.pt/produto/capacete-x/">
<span><img alt="Capacete X" src="https://caparicapeles.pt/a.jpg"></span>
<h2 class="woocommerce-loop-product__title">Capacete X</h2>
<span class="price"><span class="woocommerce-Price-amount amount"><bdi>699,00 <span>€</span></bdi></span></span></a></li>
<li class="product type-product post-2"><a class="woocommerce-LoopProduct-link" href="https://caparicapeles.pt/produto/colete-y/">
<h2 class="woocommerce-loop-product__title">Colete Y</h2>
<span class="price"><del><span class="woocommerce-Price-amount amount"><bdi>90,00 <span>€</span></bdi></span></del>
<ins><span class="woocommerce-Price-amount amount"><bdi>60,00 <span>€</span></bdi></span></ins></span></a></li></ul>
"""

ESCAPE = """
<div class="product-small box"><div class="box-image"><a href="https://www.escapeshoes.com/produto/sapatilhas-z/"><img alt="Z" src="https://www.escapeshoes.com/z.jpg"></a></div>
<div class="box-text"><div class="title-wrapper"><p class="name product-title woocommerce-loop-product__title">
<a class="woocommerce-LoopProduct-link" href="https://www.escapeshoes.com/produto/sapatilhas-z/">Sapatilhas Z</a></p></div>
<div class="price-wrapper"><span class="price"><del><span class="woocommerce-Price-amount amount"><bdi>74.94 <span>€</span></bdi></span></del>
<ins><span class="woocommerce-Price-amount amount"><bdi>44.96 <span>€</span></bdi></span></ins></span></div></div></div>
"""


def _parse(name: str, html: str):
    return ConfigurableScraper(name, STORES[name]).parse(html)


def test_caparica_preco_normal_e_promocao():
    r = _parse("caparicapeles", CAPARICA)
    assert [(x.title, x.price) for x in r] == [("Capacete X", 699.0), ("Colete Y", 60.0)]
    assert r[0].url == "https://caparicapeles.pt/produto/capacete-x/"


def test_escapeshoes_usa_o_preco_atual_e_nao_o_riscado():
    r = _parse("escapeshoes", ESCAPE)
    assert len(r) == 1
    assert r[0].title == "Sapatilhas Z" and r[0].price == 44.96


def test_lojas_novas_registadas_com_vertical():
    assert STORES["caparicapeles"]["verticals"] == ["moto"]
    assert STORES["escapeshoes"]["verticals"] == ["general"]
