"""IVA do país de destino e direito fixo de 3 € por artigo (UE, 1 jul 2026 - 1 jul 2028) em lojas fora da UE."""
from datetime import date

from backend.agents.group2_search.stores import STORES
from backend.agents.group3_logic.financial_agent import apply_costs
from backend.schemas.product import ProductResult
from backend.services.tax_calculator import calc_taxes, flat_duty_today, vat_rate

EM_VIGOR = date(2026, 12, 2)


def test_direito_fixo_so_no_periodo_em_vigor():
    assert flat_duty_today(date(2026, 6, 30)) == 0.0
    assert flat_duty_today(date(2026, 7, 1)) == 3.0
    assert flat_duty_today(date(2028, 6, 30)) == 3.0
    assert flat_duty_today(date(2028, 7, 1)) == 0.0


def test_ate_150_iva_mais_direito_fixo():
    # (100 + 0 + 3) * 23% + 3
    assert calc_taxes(100, 0, "NON_EU", today=EM_VIGOR)[0] == 26.69


def test_iva_segue_o_pais_de_destino():
    assert vat_rate("ES") == 0.21 and vat_rate("DE") == 0.19 and vat_rate("pt") == 0.23
    assert calc_taxes(100, 0, "NON_EU", dest_country="ES", today=EM_VIGOR)[0] == round((103) * 0.21 + 3, 2)


def test_preco_com_iva_incluido_so_soma_o_direito_fixo():
    taxes, notes = calc_taxes(100, 0, "NON_EU", vat_included=True, today=EM_VIGOR)
    assert taxes == 3.0 and any("IOSS" in n for n in notes)


def test_acima_de_150_iva_na_alfandega_sem_direito_fixo():
    assert calc_taxes(200, 10, "NON_EU", dest_country="PT", today=EM_VIGOR)[0] == round(210 * 0.23, 2)
    # com iva incluido a regra IOSS não vale acima de 150 €: o IVA soma-se
    assert calc_taxes(200, 0, "NON_EU", vat_included=True, today=EM_VIGOR)[0] == 46.0


def test_destino_fora_da_ue_nao_calcula():
    taxes, notes = calc_taxes(100, 0, "NON_EU", dest_country="US", today=EM_VIGOR)
    assert taxes == 0.0 and notes


def test_lojas_da_ue_nao_pagam_nada():
    assert calc_taxes(100, 0, "EU", dest_country="ES")[0] == 0.0


def test_aliexpress_decisao():
    cfg = STORES["aliexpress"]
    assert cfg["region"] == "NON_EU" and cfg["vat_included"] is True and cfg["country"] == "CN"
    p = ProductResult(store="aliexpress", external_id="1", title="Cabo", url="https://pt.aliexpress.com/item/1.html", price=20.0)
    item = apply_costs([p], {"aliexpress": {**cfg, "low_value_flat_duty": 3.0}}, "PT")[0]
    assert item.taxes == 3.0 and item.total_cost == 23.0 + (item.shipping or 0.0)


def test_apply_costs_usa_o_pais_do_utilizador():
    cfgs = {"loja_us": {"region": "NON_EU", "low_value_flat_duty": 3.0}}
    p = ProductResult(store="loja_us", external_id="1", title="X", url="https://x.com/1", price=100.0)
    pt = apply_costs([p], cfgs, "PT")[0].taxes
    de = apply_costs([p], cfgs, "DE")[0].taxes
    assert pt == round(103 * 0.23 + 3, 2) and de == round(103 * 0.19 + 3, 2)
