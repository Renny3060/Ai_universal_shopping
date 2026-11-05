from backend.agents.group2_search import public_apis as pa
from backend.agents.group3_logic.pipeline import run_group3
from backend.agents.group4_output.ui_formatter import to_rows
from backend.schemas.product import ProductResult


def test_lojas_digitais_marcadas():
    s = pa.stores()
    assert all(s[k].get("digital") for k in ("steam", "gog", "cheapshark", "itunes"))


def test_produto_digital_sem_portes_prazo_nem_garantia_estimados(monkeypatch):
    from backend.agents.group2_search.stores import STORES
    monkeypatch.setitem(STORES, "steam", pa.stores()["steam"])
    p = ProductResult(store="steam", external_id="1", title="ELDEN RING", url="https://store.steampowered.com/app/1/", price=47.99)
    ranked, _, _ = run_group3([p], wanted_text="elden ring")
    item = ranked[0]
    assert item.shipping == 0.0 and item.total_cost == 47.99
    assert item.delivery_days == 0 and not item.delivery_estimated and item.warranty_months is None
    assert not any("Portes desconhecidos" in w or "Garantia" in w for w in item.warnings)
    row = to_rows([item])[0]
    assert row["Digital"] is True and row["Entrega estimada"] is False


def test_loja_fisica_continua_com_estimativas(monkeypatch):
    p = ProductResult(store="pcdiga", external_id="1", title="SSD Kingston 1TB", url="https://www.pcdiga.com/ssd", price=60.0)
    ranked, _, _ = run_group3([p], wanted_text="ssd 1tb")
    row = to_rows(ranked)[0]
    assert row["Digital"] is False and row["Entrega estimada"] is True and row["Garantia estimada"] is True
