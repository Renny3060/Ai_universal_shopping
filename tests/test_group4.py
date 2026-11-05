import pytest

from backend.agents.group4_output.compare import compare
from backend.agents.group4_output.filters import FilterSpec, apply_filters, available_options, sort_items
from backend.agents.group4_output.ui_formatter import rejected_rows, to_rows
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct, RejectedProduct


def item(store="pcdiga", price=100.0, total=None, score=50.0, condition="new", country=None,
         title="SSD 1TB", shipping=0.0, seller=None, warnings=None):
    p = ProductResult(store=store, external_id=f"{store}-{price}-{title}", title=title,
                      url=f"https://www.{store}.pt/x", price=price, condition=condition,
                      origin_country=country, seller_name=seller)
    return RankedProduct(product=p, shipping=shipping, total_cost=total if total is not None else price,
                         score=score, warnings=warnings or [])


ITEMS = [
    item("pcdiga", 100, score=80, country="PT"),
    item("amazon", 80, score=60, country="DE", condition="used"),
    item("aliexpress", 50, score=30, country="CN", shipping=None, title="SSD 1TB NVMe"),
]


def test_sem_filtros_devolve_tudo():
    assert apply_filters(ITEMS, FilterSpec()) == ITEMS


def test_filtra_por_intervalo_de_preco():
    out = apply_filters(ITEMS, FilterSpec(min_total=60, max_total=90))
    assert [i.product.store for i in out] == ["amazon"]


def test_filtra_por_loja_estado_e_pais():
    assert len(apply_filters(ITEMS, FilterSpec(stores=["pcdiga", "amazon"]))) == 2
    assert [i.product.store for i in apply_filters(ITEMS, FilterSpec(conditions=["used"]))] == ["amazon"]
    assert [i.product.store for i in apply_filters(ITEMS, FilterSpec(countries=["pt"]))] == ["pcdiga"]


def test_origem_desconhecida_passa_no_filtro_de_pais():
    out = apply_filters([item(country=None)], FilterSpec(countries=["PT"]))
    assert len(out) == 1


def test_portes_conhecidos_e_score_minimo():
    assert len(apply_filters(ITEMS, FilterSpec(only_known_shipping=True))) == 2
    assert [i.product.store for i in apply_filters(ITEMS, FilterSpec(min_score=70))] == ["pcdiga"]


def test_filtro_de_texto_exige_todas_as_palavras():
    out = apply_filters(ITEMS, FilterSpec(text="ssd nvme"))
    assert [i.product.store for i in out] == ["aliexpress"]


def test_vendedor_proprio():
    external = item("worten", 10, seller="LojaWeb")
    own = item("worten", 11, seller="Worten")
    out = apply_filters([external, own], FilterSpec(only_own_seller=True))
    assert out == [own]


def test_ordenacoes():
    assert [i.product.store for i in sort_items(ITEMS, "best_value")] == ["pcdiga", "amazon", "aliexpress"]
    assert [i.product.store for i in sort_items(ITEMS, "cheapest")] == ["aliexpress", "amazon", "pcdiga"]
    assert [i.product.store for i in sort_items(ITEMS, "price_desc")] == ["pcdiga", "amazon", "aliexpress"]
    assert [i.product.store for i in sort_items(ITEMS, "store")] == ["aliexpress", "amazon", "pcdiga"]


def test_ordenacao_desconhecida_falha():
    with pytest.raises(ValueError):
        sort_items(ITEMS, "magia")


def test_opcoes_disponiveis():
    o = available_options(ITEMS)
    assert o["stores"] == ["aliexpress", "amazon", "pcdiga"]
    assert o["countries"] == ["CN", "DE", "PT"]
    assert (o["min_total"], o["max_total"]) == (50, 100)
    assert available_options([])["max_total"] == 0.0


def test_comparador_mais_barata_diferente_do_melhor_valor():
    c = compare(ITEMS)
    assert c.rows[c.cheapest]["Loja"] == "aliexpress"
    assert c.rows[c.best_score]["Loja"] == "pcdiga"
    assert "Mais barata" in c.verdict and "50,00 €" in c.verdict
    assert any("portes desconhecidos" in n for n in c.notes)
    assert any("Estados diferentes" in n for n in c.notes)


def test_comparador_vencedor_unico():
    c = compare([item("a", 10, score=90), item("b", 20, score=40)])
    assert "ganha nas duas frentes" in c.verdict


def test_comparador_limites():
    with pytest.raises(ValueError):
        compare(ITEMS[:1])
    with pytest.raises(ValueError):
        compare(ITEMS * 3)


def test_formatador_ui():
    rows = to_rows([item("pcdiga", 100, country="PT")])
    assert rows[0]["Estado"] == "Novo" and rows[0]["Loja"] == "pcdiga"
    assert rows[0]["Seguro"] in ("🔒", "⚠️")
    bad = to_rows([RankedProduct(
        product=ProductResult(store="pcdiga", external_id="1", title="x", url="http://1.2.3.4/x", price=1),
        total_cost=1)])
    assert bad[0]["Seguro"] == "⚠️"


def test_linhas_rejeitados():
    r = RejectedProduct(product=ITEMS[0].product, reason="acessório")
    assert rejected_rows([r])[0]["Motivo"] == "acessório"
