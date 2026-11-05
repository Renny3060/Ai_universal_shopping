from backend.agents.group3_logic.outliers import split_outliers
from backend.agents.group3_logic.pipeline import run_group3
from backend.agents.group3_logic.relevance_rules import reason_for
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct

FAN = "Original novo rtx4070 87mm pla09215s12h gpu substituição ventoinha de refrigeração"


def test_peca_de_substituicao_e_rejeitada_em_tecnologia():
    assert "peça de substituição" in reason_for(FAN, "RTX 4070 super")
    assert reason_for("ASUS Dual RTX 4070 Super 12GB 3 ventoinhas", "RTX 4070 super") is None   # placa verdadeira
    assert reason_for("Replacement backplate for GPU", "rtx 4070") is not None


def test_quem_pede_a_peca_recebe_a_peca():
    assert reason_for(FAN, "ventoinha de substituição rtx 4070") is None


def test_consumiveis_de_substituicao_passam():
    assert reason_for("Tinteiro de substituição HP 305XL preto", "tinteiro hp 305") is None
    assert reason_for("Filtro de substituição para aspirador", "filtro aspirador") is None


def test_carros_e_motos_nao_perdem_pecas():
    assert reason_for("Escape de substituição Yamaha MT-07", "escape mt-07", "moto") is None
    assert reason_for("Escape de substituição Yamaha MT-07", "escape mt-07", "cars") is None


def _item(price, n, title="Placa Gráfica RTX 4070 Super"):
    p = ProductResult(store="pcdiga", external_id=str(n), title=f"{title} {n}", url=f"https://www.pcdiga.com/{n}", price=price)
    return RankedProduct(product=p, shipping=0.0, total_cost=price)


def test_preco_atipico_com_poucos_resultados():
    items = [_item(p, i) for i, p in enumerate([450, 480, 500, 520, 540, 600, 12.65])]   # 7 itens (< 8)
    ok, rej = split_outliers(items)
    assert [r.product.price for r in rej] == [12.65]


def test_poucos_resultados_nao_rejeita_usados_legitimos():
    items = [_item(p, i) for i, p in enumerate([450, 480, 500, 520, 540, 600, 220])]       # 220 > 20% da mediana
    ok, rej = split_outliers(items)
    assert rej == [] and len(ok) == 7


def test_menos_de_5_itens_continua_sem_filtro():
    items = [_item(p, i) for i, p in enumerate([500, 520, 12.65])]
    assert split_outliers(items)[1] == []


def test_caso_real_do_roadmap_no_pipeline():
    results = [ProductResult(store="pcdiga", external_id=f"g{i}", title=f"Placa Gráfica ASUS RTX 4070 Super {i}",
                             url=f"https://www.pcdiga.com/g{i}", price=p)
               for i, p in enumerate([700, 720, 760, 790, 810, 840])]
    results.append(ProductResult(store="aliexpress", external_id="fan", title=FAN,
                                 url="https://www.aliexpress.com/item/fan", price=12.65))
    ranked, rejected, _ = run_group3(results, wanted_text="RTX 4070 super", max_budget=900)
    assert "fan" not in {r.product.external_id for r in ranked}
    assert any(r.product.external_id == "fan" for r in rejected)
