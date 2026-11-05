from backend.agents.group3_logic.enrichment import enrich
from backend.agents.group3_logic.scoring_agent import rank
from backend.agents.group4_output.filters import FilterSpec, apply_filters, available_options
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct
from backend.services.delivery import estimate_delivery
from backend.services.regions import country_region, store_region, stores_in_regions
from backend.services.vendor_filter import assess_vendor, normalize_rating
from backend.services.warranty import estimate_warranty

STORES_T = {
    "pt_shop": {"country": "PT", "own_seller_names": ["pt shop"]},
    "es_shop": {"country": "ES"},
    "us_shop": {"country": "US"},
    "cn_shop": {"country": "CN"},
    "olx_like": {"country": "PT", "private_listings": True},
    "fixed": {"country": "PT", "delivery_days": 2},
}


def ranked(store, price=100.0, condition="new", seller=None, rating=None, **kw):
    p = ProductResult(store=store, external_id=store + str(price), title="SSD", url="https://x.pt/a",
                      price=price, condition=condition, seller_name=seller, seller_rating=rating, **kw)
    return RankedProduct(product=p, total_cost=price)


# ---------- regiões ----------
def test_regioes():
    assert [country_region(c) for c in ["PT", "es", "DE", "US", "CN", None]] == ["PT", "EU", "EU", "US", "WORLD", "WORLD"]
    assert store_region({"country": "ES"}) == "EU"
    assert store_region({"country": "CN", "region_group": "eu"}) == "EU"     # override manual


def test_eu_inclui_pt_na_selecao_de_lojas():
    assert set(stores_in_regions(STORES_T, ["EU"])) == {"pt_shop", "es_shop", "olx_like", "fixed"}
    assert stores_in_regions(STORES_T, ["US"]) == ["us_shop"]
    assert set(stores_in_regions(STORES_T, [])) == set(STORES_T)


# ---------- garantia ----------
def test_garantia_pt_nova_e_usada():
    assert estimate_warranty("new", STORES_T["pt_shop"]).months == 36
    assert estimate_warranty("used", STORES_T["pt_shop"]).months == 18
    assert estimate_warranty("new", STORES_T["es_shop"]).months == 24
    assert estimate_warranty("refurbished", STORES_T["es_shop"]).months == 12


def test_garantia_fora_da_ue_e_desconhecida_e_particular_e_zero():
    w = estimate_warranty("new", STORES_T["us_shop"])
    assert w.months is None and w.estimated
    assert estimate_warranty("used", STORES_T["olx_like"]).months == 0


def test_garantia_da_loja_tem_prioridade():
    w = estimate_warranty("new", STORES_T["us_shop"], listed_months=12)
    assert (w.months, w.estimated) == (12, False)


# ---------- entrega ----------
def test_entrega_por_rota():
    assert estimate_delivery(STORES_T["pt_shop"], "PT").days == 3
    assert estimate_delivery(STORES_T["es_shop"], "PT").days == 7
    assert estimate_delivery(STORES_T["us_shop"], "PT").days == 15
    assert estimate_delivery(STORES_T["cn_shop"], "PT").days == 25


def test_entrega_prazos_conhecidos_mandam():
    assert estimate_delivery(STORES_T["fixed"], "PT").days == 2
    d = estimate_delivery(STORES_T["cn_shop"], "PT", listed_days=9)
    assert (d.days, d.estimated) == (9, False)


def test_entrega_sem_origem_nao_inventa():
    d = estimate_delivery({}, "PT")
    assert d.days is None and d.ships_from is None


def test_origem_do_artigo_substitui_a_da_loja():
    d = estimate_delivery(STORES_T["pt_shop"], "PT", origin_country="CN")
    assert d.ships_from == "CN" and d.days == 25


# ---------- vendedor ----------
def test_normalizar_avaliacao():
    assert normalize_rating(4.5) == 4.5
    assert normalize_rating(9) == 4.5
    assert normalize_rating(90) == 4.5
    assert normalize_rating(None) is None and normalize_rating(-1) is None and normalize_rating(500) is None


def test_risco_do_vendedor():
    cfg = STORES_T["pt_shop"]
    assert assess_vendor("pt_shop", "X", 2.0, cfg).risk == "high"
    assert assess_vendor("pt_shop", "X", 4.0, cfg).risk == "medium"
    assert assess_vendor("pt_shop", "X", 4.8, cfg).risk == "low"
    assert assess_vendor("pt_shop", "Outro", None, {"own_seller_names": ["pt shop"]}).risk == "medium"
    assert assess_vendor("pt_shop", "PT Shop", None, {"own_seller_names": ["pt shop"]}).risk == "low"
    assert assess_vendor("x", None, None, {}).risk == "unknown"
    assert assess_vendor("olx_like", None, None, STORES_T["olx_like"]).risk == "medium"


# ---------- enriquecimento, score e filtros ----------
def test_enriquecimento_preenche_campos_e_avisos():
    items = enrich([ranked("us_shop"), ranked("pt_shop", seller="PT Shop"), ranked("pt_shop", 90, rating=1.0)],
                   STORES_T, "PT")
    us, pt, bad = items
    assert (us.delivery_days, us.warranty_months, us.store_region) == (15, None, "US")
    assert any("fora da UE" in w for w in us.warnings)
    assert (pt.delivery_days, pt.warranty_months, pt.vendor_risk) == (3, 36, "low")
    assert bad.vendor_risk == "high" and any("risco alto" in w for w in bad.warnings)


def test_vendedor_de_risco_alto_perde_pontos_no_ranking():
    a, b = ranked("pt_shop", 100), ranked("pt_shop", 100.0)
    b.product = b.product.model_copy(update={"external_id": "b"})
    b.vendor_risk = "high"
    out = rank([a, b])
    assert out[0] is a and a.score - b.score == 20.0


def test_filtros_novos():
    items = enrich([ranked("pt_shop", 100, seller="PT Shop"), ranked("es_shop", 90),
                    ranked("us_shop", 80), ranked("cn_shop", 70, rating=1.0)], STORES_T, "PT")
    names = lambda spec: [i.product.store for i in apply_filters(items, spec)]
    assert names(FilterSpec(max_delivery_days=7)) == ["pt_shop", "es_shop"]
    assert names(FilterSpec(min_warranty_months=24)) == ["pt_shop", "es_shop"]   # US/CN: garantia desconhecida
    assert names(FilterSpec(exclude_high_risk_vendors=True)) == ["pt_shop", "es_shop", "us_shop"]
    assert names(FilterSpec(regions=["EU"])) == ["pt_shop", "es_shop"]
    assert names(FilterSpec(regions=["US", "WORLD"])) == ["us_shop", "cn_shop"]
    assert available_options(items)["regions"] == ["EU", "PT", "US", "WORLD"]
