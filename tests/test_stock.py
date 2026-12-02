"""Verificador de stock: esgotados continuam visíveis (há lojas com aviso de reposição), assinalados e no fim."""
import sys
from pathlib import Path

from backend.agents.group2_search.product_page import read_product_page
from backend.agents.group3_logic.financial_agent import OUT_OF_STOCK_WARNING, apply_costs
from backend.agents.group3_logic.refine import apply_facts
from backend.agents.group4_output.filters import FilterSpec, apply_filters, sort_items
from backend.agents.group4_output.ui_formatter import to_rows
from backend.schemas.product import ProductResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))
import ui  # noqa: E402


def _items():
    mk = lambda n, price, stock: ProductResult(store="loja", external_id=str(n), title=f"SSD {n}", price=price,   # noqa: E731
                                               url=f"https://x.pt/{n}", in_stock=stock)
    return apply_costs([mk(1, 50.0, False), mk(2, 80.0, True), mk(3, 60.0, True)], {"loja": {}})


def test_esgotado_fica_assinalado_e_continua_a_aparecer():
    items = _items()
    assert OUT_OF_STOCK_WARNING in items[0].warnings and OUT_OF_STOCK_WARNING not in items[1].warnings
    assert len(apply_filters(items, FilterSpec())) == 3                      # por defeito não se esconde nada


def test_esconder_esgotados_e_opcional():
    shown = apply_filters(_items(), FilterSpec(hide_out_of_stock=True))
    assert [i.product.title for i in shown] == ["SSD 2", "SSD 3"]


def test_esgotados_vao_para_o_fim_mesmo_sendo_os_mais_baratos():
    assert [i.product.title for i in sort_items(_items(), "cheapest")] == ["SSD 3", "SSD 2", "SSD 1"]
    assert sort_items(_items(), "best_value")[-1].product.title == "SSD 1"


def test_cartao_mostra_sem_stock_e_aviso_de_reposicao():
    row = to_rows(_items())[0]
    assert row["Stock"] == "Esgotado"
    html = ui.card_html(row)
    assert "De momento sem stock" in html and "aviso" in html
    assert "De momento sem stock" not in ui.card_html(to_rows(_items())[1])


def test_pagina_corrige_a_listagem_nos_dois_sentidos():
    item = _items()[0]                                                       # listagem: esgotado
    apply_facts(item, read_product_page('<meta property="product:availability" content="in stock">'), {})
    assert item.product.in_stock and item.stock_confirmed and OUT_OF_STOCK_WARNING not in item.warnings
    apply_facts(item, read_product_page('<meta property="product:availability" content="out of stock">'), {})
    assert not item.product.in_stock and not item.stock_confirmed


def test_texto_da_zona_de_disponibilidade_sem_dados_estruturados():
    assert read_product_page('<div class="product-stock">Esgotado</div>').in_stock is False
    assert read_product_page('<span id="availability">Em stock</span>').in_stock is True
    assert read_product_page('<span class="stock">Indisponível</span>').in_stock is False
    # «esgotado» num bloco longo/relacionado não conta
    longo = '<div class="related-stock">' + "Outros artigos esgotados " * 10 + "</div>"
    assert read_product_page(longo).in_stock is None
    assert read_product_page("<p>sem informação</p>").in_stock is None
