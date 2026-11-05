import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.agents.group2_search.product_page import read_product_page
from backend.agents.group3_logic.refine import apply_facts, refine_top
from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import Favorite, FavoriteFolder, PriceHistory, Product
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct
from backend.services.price_refresh import record_price, refresh_favorites


def page(offer=None, extra="", meta=""):
    ld = {"@context": "https://schema.org", "@type": "Product", "name": "SSD 1TB", "offers": offer or {}}
    return (f'<html><head>{meta}<script type="application/ld+json">{json.dumps(ld)}</script></head>'
            f"<body><h1>SSD 1TB</h1>{extra}</body></html>")


OFFER = {"@type": "Offer", "price": "59.90", "priceCurrency": "EUR", "availability": "https://schema.org/InStock"}


# ---------- leitor de página ----------
def test_jsonld_preco_stock_portes_e_prazo():
    offer = {**OFFER, "shippingDetails": {"@type": "OfferShippingDetails",
             "shippingRate": {"@type": "MonetaryAmount", "value": "3.99", "currency": "EUR"},
             "deliveryTime": {"@type": "ShippingDeliveryTime", "handlingTime": {"maxValue": 1}, "transitTime": {"maxValue": 3}}}}
    f = read_product_page(page(offer))
    assert (f.price, f.currency, f.in_stock, f.shipping, f.delivery_days) == (59.9, "EUR", True, 3.99, 4)
    assert f.sources == {"price": "jsonld", "in_stock": "jsonld", "shipping": "jsonld", "delivery_days": "jsonld"}


@pytest.mark.parametrize("avail,expected", [
    ("https://schema.org/OutOfStock", False), ("http://schema.org/SoldOut", False), ("InStock", True),
    ("https://schema.org/PreOrder", True), ("", None), ("coisa-estranha", None)])
def test_disponibilidade(avail, expected):
    assert read_product_page(page({**OFFER, "availability": avail})).in_stock is expected


def test_aggregate_offer_usa_o_preco_mais_baixo():
    f = read_product_page(page({"@type": "AggregateOffer", "lowPrice": "49.00", "highPrice": "99", "priceCurrency": "EUR"}))
    assert f.price == 49.0


def test_meta_tags_quando_nao_ha_jsonld():
    html = ('<html><head><meta property="product:price:amount" content="129,90"><meta property="product:price:currency" content="EUR">'
            '<meta property="product:availability" content="out of stock"></head><body></body></html>')
    f = read_product_page(html)
    assert (f.price, f.in_stock, f.sources["in_stock"]) == (129.9, False, "meta")


@pytest.mark.parametrize("text,expected", [
    ("Portes grátis em compras acima de 50 €", 0.0), ("Free shipping on this item", 0.0), ("Versandkostenfrei", 0.0),
    ("Portes: 4,99 €", 4.99), ("Shipping from $7.50", 7.5), ("Envio 3,50 € para Portugal", 3.5),
    ("Sem informação de envio", None), ("Preço 59,90 €", None)])
def test_portes_por_texto(text, expected):
    f = read_product_page(page(OFFER, extra=f"<p>{text}</p>"))
    assert f.shipping == expected


def test_nunca_assume_stock_nem_portes():
    f = read_product_page("<html><body><p>Olá</p></body></html>")
    assert (f.price, f.in_stock, f.shipping, f.delivery_days) == (None, None, None, None)
    assert read_product_page("<html><script type='application/ld+json'>{partido</script></html>").price is None


# ---------- refinamento ----------
def ranked(price=100.0, shipping=None, store="loja", currency="EUR"):
    p = ProductResult(store=store, external_id="1", title="SSD", url="https://loja.pt/p/1", price=price, currency=currency)
    return RankedProduct(product=p, shipping=shipping, total_cost=price, score=80.0,
                         warnings=["Portes desconhecidos (não incluídos no total)."] if shipping is None else [])


def test_portes_reais_atualizam_o_total_e_tiram_o_aviso():
    item = apply_facts(ranked(100), read_product_page(page(OFFER, extra="<p>Portes: 4,99 €</p>")), {})
    assert item.shipping == 4.99 and item.total_cost == 104.99
    assert not any("Portes desconhecidos" in w for w in item.warnings)


def test_portes_extra_ue_recalculam_impostos():
    item = apply_facts(ranked(100), read_product_page(page(OFFER, extra="<p>Portes: 10,00 €</p>")), {"region": "NON_EU"})
    assert item.taxes > 0 and item.total_cost == round(100 + 10 + item.taxes, 2)


def test_esgotado_penaliza_e_avisa():
    item = apply_facts(ranked(100, shipping=0.0), read_product_page(page({**OFFER, "availability": "OutOfStock"})), {})
    assert item.product.in_stock is False and item.score == 30.0 and any("esgotado" in w for w in item.warnings)


def test_preco_diferente_avisa_sem_alterar_o_total():
    item = apply_facts(ranked(100, shipping=0.0), read_product_page(page({**OFFER, "price": "120.00"})), {})
    assert any("difere da listagem" in w for w in item.warnings) and item.total_cost == 100


def test_prazo_real_substitui_a_estimativa():
    item = ranked(100, shipping=0.0)
    item.delivery_days, item.delivery_estimated = 15, True
    offer = {**OFFER, "shippingDetails": {"deliveryTime": {"transitTime": {"maxValue": 2}}}}
    apply_facts(item, read_product_page(page(offer)), {})
    assert (item.delivery_days, item.delivery_estimated) == (2, False)


def test_refine_top_so_toca_nos_primeiros_e_isola_erros():
    items = [ranked(10 + i, store=f"s{i}") for i in range(5)]
    for i, it in enumerate(items):
        it.product = it.product.model_copy(update={"url": f"https://s{i}.pt/p"})
    pages = {"https://s0.pt/p": page(OFFER, "<p>Portes: 2,00 €</p>"), "https://s2.pt/p": page(OFFER, "<p>Portes grátis</p>")}
    asked = []

    def fetch(url, country):
        asked.append(url)
        if url not in pages:
            raise TimeoutError("lenta")
        return pages[url]
    out, errors = refine_top(items, {}, top=3, fetch=fetch)
    assert sorted(asked) == ["https://s0.pt/p", "https://s1.pt/p", "https://s2.pt/p"]       # s3 e s4 intactos
    assert out[0].shipping == 2.0 and out[2].shipping == 0.0 and out[1].shipping is None
    assert list(errors) == ["https://s1.pt/p"] and out[3].shipping is None


# ---------- atualização de favoritos ----------
@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as s:
        folder = FavoriteFolder(name="Geral")
        s.add(folder)
        for i in range(3):
            prod = Product(store="loja", external_id=str(i), title=f"P{i}", url=f"https://loja.pt/p/{i}")
            s.add(prod)
            s.flush()
            s.add(Favorite(folder_id=folder.id, product_id=prod.id))
        s.commit()
        yield s


def test_refresh_grava_precos_e_reporta_erros(db):
    pages = {"https://loja.pt/p/0": page({**OFFER, "price": "50.00"}), "https://loja.pt/p/1": page({**OFFER, "price": "60.00", "priceCurrency": "USD"}),
             "https://loja.pt/p/2": "<html><body>sem dados</body></html>"}
    r = refresh_favorites(db, fetch=lambda url, c: pages[url], store_cfgs={})
    assert (r["checked"], r["recorded"]) == (3, 2) and list(r["errors"]) == ["https://loja.pt/p/2"]
    prices = {h.product.external_id: (h.price, h.currency) for h in db.query(PriceHistory)}
    assert prices["0"] == (50.0, "EUR")
    assert prices["1"][0] != 60.0 and prices["1"][1] == "EUR"           # USD convertido


def test_refresh_falha_de_rede_nao_pára_as_outras(db):
    def fetch(url, c):
        if url.endswith("/0"):
            raise ConnectionError("sem rede")
        return page(OFFER)
    r = refresh_favorites(db, fetch=fetch, store_cfgs={})
    assert r["recorded"] == 2 and "ConnectionError" in r["errors"]["https://loja.pt/p/0"]


def test_record_price_nao_repete_o_mesmo_preco_em_seguida(db):
    prod = db.query(Product).first()
    now = datetime.now(timezone.utc)
    assert record_price(db, prod, 50.0, now=now) is True
    db.flush()
    assert record_price(db, prod, 50.0, now=now + timedelta(hours=1)) is False        # igual e recente
    assert record_price(db, prod, 45.0, now=now + timedelta(hours=1)) is True          # mudou
    db.flush()
    assert record_price(db, prod, 45.0, now=now + timedelta(hours=8)) is True          # igual mas antigo


def test_portes_em_dolares_sao_convertidos_com_a_taxa_do_preco():
    item = ranked(100.0, store="loja")
    item.product = item.product.model_copy(update={"original_price": 110.0, "original_currency": "USD"})   # taxa 1,10
    apply_facts(item, read_product_page(page(OFFER, extra="<p>Shipping: $11.00</p>")), {})
    assert item.shipping == 10.0 and item.total_cost == 110.0
