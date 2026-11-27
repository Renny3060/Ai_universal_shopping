"""Regressões da auditoria de group1_input / group3_logic / utils."""
from backend.agents.group1_input.compatibility_agent import (
    check_compatibility, derive_constraints, detect_board_socket, gpu_min_psu)
from backend.agents.group3_logic import category_llm
from backend.agents.group3_logic.relevance_rules import reason_for
from backend.agents.group3_logic.scoring_agent import rank
from backend.agents.group3_logic.spec_check import extract_spec
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct
from backend.utils.brands import find_brands
from backend.utils.parsing import parse_price
from backend.utils.query_cleaning import extract_budget


def _item(price, title="Artigo", total=None):
    p = ProductResult(title=title, price=price, url="https://x.pt/a", store="x", external_id="1")
    return RankedProduct(product=p, shipping=0.0, taxes=0.0, total_cost=price if total is None else total)


def test_rank_all_free_items_no_zero_division():
    out = rank([_item(0.0), _item(0.0)])
    assert len(out) == 2 and all(0 <= i.score <= 100 for i in out)


def test_parse_price_narrow_nbsp():
    assert parse_price("1 299,99 €") == 1299.99
    assert parse_price("1 299,99 €") == 1299.99


def test_budget_narrow_nbsp():
    assert extract_budget("até 1 500 euros") == 1500.0


def test_board_socket_not_fooled_by_dram4():
    assert detect_board_socket("Kit DRAM 4 slots") is None
    assert detect_board_socket("Gigabyte B650 AM5") == "AM5"
    assert detect_board_socket("MSI LGA 1700 board") == "LGA1700"


def test_psu_as_text_does_not_crash():
    r = check_compatibility({"gpu": "RTX 4090", "psu_watts": "650W"})
    assert not r.ok
    assert check_compatibility({"gpu": "RTX 4090", "psu_watts": 1000}).ok


def test_gpu_psu_ignores_prices():
    assert gpu_min_psu("portátil até 4060€") is None
    assert gpu_min_psu("rtx 4060") == 550
    assert not [c for c in derive_constraints("monitor até 3080 euros") if c.attribute == "psu_watts"]


def test_lego_not_in_legion():
    assert reason_for("LEGO Technic carro", "lenovo legion") is not None   # brinquedo, o pedido não é lego
    assert reason_for("LEGO Technic carro", "lego technic") is None


def test_compact_answers_unicode_digit():
    batch = category_llm._from_compact(["²:laptop", " 1:ssd", "x:cpu"], 3)
    assert [(i.id, i.category) for i in batch.items] == [(1, "ssd")]


def test_extract_spec_unknown_attribute():
    assert extract_spec("Portátil 16GB", "cpu_ghz") is None


def test_find_brands_none():
    assert find_brands(None) == []
