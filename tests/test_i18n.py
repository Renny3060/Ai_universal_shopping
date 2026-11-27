"""Línguas (pt/en/es), moeda de apresentação e países. O que mais importa aqui: não falta nenhuma tradução, os marcadores
{assim} batem certo em todas as línguas, e duas sessões em línguas diferentes nunca se misturam."""
import re
import threading

import pytest

from backend import i18n
from backend.locales import patterns
from backend.locales.en import CATALOG as EN
from backend.locales.es import CATALOG as ES
from frontend import ui
from scripts.extract_msgids import all_ids

PLACEHOLDER = re.compile(r"\{(\w+)\}")


@pytest.fixture(autouse=True)
def _reset():
    i18n.set_language("pt")
    i18n.set_currency("EUR")
    yield
    i18n.set_language("pt")
    i18n.set_currency("EUR")


# ---------- cobertura ----------
@pytest.mark.parametrize("name,catalog", [("en", EN), ("es", ES)])
def test_nao_falta_nenhuma_traducao(name, catalog):
    missing = [i for i in all_ids() if i not in catalog]
    assert not missing, f"sem tradução em {name}: {missing[:8]}"


@pytest.mark.parametrize("name,catalog", [("en", EN), ("es", ES)])
def test_marcadores_iguais_em_todas_as_linguas(name, catalog):
    bad = [(k, v) for k, v in catalog.items() if set(PLACEHOLDER.findall(k)) != set(PLACEHOLDER.findall(v))]
    assert not bad, f"marcadores diferentes em {name}: {bad[:3]}"


@pytest.mark.parametrize("name,catalog", [("en", EN), ("es", ES)])
def test_traducoes_nao_estao_vazias_nem_com_texto_em_falta(name, catalog):
    assert all(v.strip() for v in catalog.values())
    assert sum(1 for k, v in catalog.items() if k == v) < len(catalog) * 0.25         # a maioria é mesmo traduzida


def test_modelos_de_mensagens_do_backend_sao_validos():
    for rx, en, es in patterns.PATTERNS:
        compiled = re.compile(rx, re.S)
        for tmpl in (en, es):
            used = {int(i) for i in re.findall(r"\{(\d+)\}", tmpl)}
            assert all(i < compiled.groups for i in used), (rx, tmpl)
            tmpl.format(*["x"] * compiled.groups)


# ---------- t() e t_dyn() ----------
def test_t_em_portugues_devolve_o_original_e_preenche_marcadores():
    assert i18n.t("Pesquisar") == "Pesquisar"
    assert i18n.t("{n} lojas ligadas", n=82) == "82 lojas ligadas"


def test_t_traduz_e_nunca_falha():
    i18n.set_language("en")
    assert i18n.t("Pesquisar") == "Search" and i18n.t("{n} lojas ligadas", n=82) == "82 stores connected"
    assert i18n.t("texto que nao existe {x}", x=1) == "texto que nao existe 1"            # sem tradução: o original
    assert i18n.t("{n} lojas ligadas", errado=1) == "{n} lojas ligadas"                       # marcador em falta: não rebenta
    i18n.set_language("es")
    assert i18n.t("Pesquisar") == "Buscar"


def test_lingua_invalida_cai_para_portugues():
    assert i18n.set_language("fr") == "pt" and i18n.set_language("EN-us") == "en" and i18n.set_language(None) == "pt"
    assert i18n.normalize_language("es_ES") == "es"


@pytest.mark.parametrize("pt,en,es", [
    ("Portes desconhecidos (não incluídos no total).", "Unknown shipping (not included in the total).", "Envío desconocido (no incluido en el total)."),
    ("Vendido por Loja X (vendedor externo): portes e prazo podem diferir da loja.", "Sold by Loja X (third-party seller)", "Vendido por Loja X (vendedor externo)"),
    ("3 listagens iguais nesta loja (só se mostra 1).", "3 identical listings in this store", "3 anuncios iguales en esta tienda"),
    ("Mínimo legal estimado (24 meses); confirmar na loja.", "Estimated legal minimum (24 months)", "Mínimo legal estimado (24 meses)"),
    ("Vendedor de risco alto: Avaliação do vendedor baixa (2.1/5).", "High-risk seller: Seller rating low (2.1/5).", "Vendedor de riesgo alto: Valoración del vendedor baja (2.1/5)."),
    ("termo: ssd | orçamento: até 80 € | estado: used", "term: ssd | budget: up to 80 € | condition: used", "término: ssd | presupuesto: hasta 80 € | estado: used"),
    ("Desceu 12%: de 50.00 € para 44.00 €.", "Dropped 12%: from 50.00 € to 44.00 €.", "Bajó un 12%: de 50.00 € a 44.00 €."),
    ("Sem resultados nesta loja para este termo.", "No results in this store for this term.", "Sin resultados en esta tienda para este término."),
    ("estado diferente (Usado; pedido: Novo)", "different condition (Used; requested: New)", "estado distinto (Usado; pedido: Nuevo)"),
])
def test_mensagens_geradas_pelo_backend_sao_traduzidas(pt, en, es):
    i18n.set_language("en")
    assert i18n.t_dyn(pt).startswith(en[:30]) and "ã" not in i18n.t_dyn(pt).split("(")[0]
    i18n.set_language("es")
    assert i18n.t_dyn(pt).startswith(es[:30])
    i18n.set_language("pt")
    assert i18n.t_dyn(pt) == pt


def test_t_dyn_com_texto_desconhecido_ou_invalido_devolve_o_mesmo():
    i18n.set_language("en")
    assert i18n.t_dyn("Frase que ninguém previu.") == "Frase que ninguém previu."
    assert i18n.t_dyn("") == "" and i18n.t_dyn(None) is None and i18n.t_dyn(5) == 5


def test_mensagens_reais_do_backend_tem_modelo():
    """Gera mensagens verdadeiras e confirma que cada uma é traduzida (apanha mensagens novas sem modelo)."""
    from backend.services.warranty import estimate_warranty
    from backend.services.vendor_filter import assess_vendor
    i18n.set_language("en")
    w = estimate_warranty("new", {"country": "PT"}, None, None)
    assert i18n.t_dyn(w.note) != w.note, w.note
    v = assess_vendor("x", None, 2.0, {})
    assert i18n.t_dyn(v.reason) != v.reason, v.reason


# ---------- isolamento entre sessões ----------
def test_duas_sessoes_em_linguas_diferentes_nao_se_misturam():
    out: dict = {}
    barrier = threading.Barrier(2)

    def session(lang, cur):
        i18n.set_language(lang)
        i18n.set_currency(cur)
        barrier.wait()                                         # as duas a correr ao mesmo tempo
        out[lang] = (i18n.t("Pesquisar"), i18n.money(100), i18n.language(), i18n.currency())

    ts = [threading.Thread(target=session, args=("en", "USD")), threading.Thread(target=session, args=("es", "GBP"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert out["en"][0] == "Search" and out["en"][2:] == ("en", "USD") and "$" in out["en"][1]
    assert out["es"][0] == "Buscar" and out["es"][2:] == ("es", "GBP") and "£" in out["es"][1]


# ---------- dinheiro ----------
def test_formato_do_dinheiro_por_lingua():
    assert i18n.format_amount(1234.5, "EUR", "pt") == "1 234,50 €"
    assert i18n.format_amount(1234.5, "EUR", "es") == "1.234,50 €"
    assert i18n.format_amount(1234.5, "EUR", "en") == "€1,234.50"
    assert i18n.format_amount(-5, "USD", "en") == "-$5.00"
    assert i18n.format_amount(1234.5, "CHF", "en") == "CHF 1,234.50" and i18n.format_amount(1234.5, "CHF", "pt") == "1 234,50 CHF"
    assert i18n.format_amount(163000, "JPY", "en") == "¥163,000"                           # sem casas decimais


def test_conversao_de_apresentacao(monkeypatch):
    monkeypatch.setattr(i18n, "rate", lambda cur: {"USD": 2.0, "JPY": 100.0}.get(cur))
    i18n.set_currency("USD")
    i18n.set_language("en")
    assert i18n.money(50) == "$100.00"
    assert i18n.convert_from_eur(10, "JPY") == 1000.0 and i18n.convert_from_eur(10, "EUR") == 10.0
    assert i18n.money(None) == "—" and i18n.money("abc") == "—"


def test_moeda_sem_taxa_volta_ao_euro(monkeypatch):
    monkeypatch.setattr(i18n, "rate", lambda cur: None)
    i18n.set_currency("USD")
    assert i18n.money(10, lang="pt") == "10,00 €"                                         # nunca mostra um valor errado


def test_moeda_desconhecida_na_sessao_cai_para_euro():
    assert i18n.set_currency("XXX") == "EUR" and i18n.set_currency("usd") == "USD"


def test_ui_usa_a_moeda_e_a_lingua_da_sessao(monkeypatch):
    monkeypatch.setattr(i18n, "rate", lambda cur: {"USD": 1.1}.get(cur))
    i18n.set_language("en")
    i18n.set_currency("USD")
    html = ui.card_html({"Título": "SSD", "Loja": "pcdiga", "Link": "https://x.pt/a", "Total (€)": 100.0, "Preço (€)": 100.0, "Portes (€)": 0.0})
    assert "$110.00" in html and "Free shipping" in html and "View in store" in html
    i18n.set_language("es")
    assert "Envío gratis" in ui.card_html({"Título": "SSD", "Loja": "x", "Link": "https://x.pt/a", "Total (€)": 1, "Preço (€)": 1, "Portes (€)": 0.0})


def test_tabela_na_moeda_e_lingua_da_sessao(monkeypatch):
    monkeypatch.setattr(i18n, "rate", lambda cur: {"USD": 2.0}.get(cur))
    i18n.set_language("en")
    i18n.set_currency("USD")
    rows = [{"Score": 80, "Total (€)": 10.0, "Preço (€)": 9.0, "Portes (€)": 1.0, "Loja": "x", "Estado": "Usado", "Risco vendedor": "Alto", "Título": "t", "Link": "u"}]
    df, fmts = ui.table_frame(rows, 2.0, "$")
    assert list(df.columns)[:4] == ["Score", "Total ($)", "Price ($)", "Shipping ($)"] and df["Total ($)"][0] == 20.0
    assert fmts["Total ($)"] == "%.2f $" and df["Condition"][0] == "Used (second-hand)" and df["Seller risk"][0] == "High"


# ---------- países ----------
def test_paises_tem_nome_nas_tres_linguas_e_moeda():
    assert i18n.country_name("DE", "pt") == "Alemanha" and i18n.country_name("DE", "en") == "Germany" and i18n.country_name("DE", "es") == "Alemania"
    assert i18n.country_name("ZZ", "en") == "ZZ" and i18n.country_name("", "en") == ""
    for code in i18n.COUNTRIES:
        assert i18n.default_currency_for(code) in i18n.CURRENCY_NAMES, code
    assert i18n.default_currency_for("US") == "USD" and i18n.default_currency_for("PT") == "EUR" and i18n.default_currency_for("JP") == "JPY"


# ---------- o pedido noutras línguas ----------
@pytest.mark.parametrize("query,term,max_budget,conds", [
    ("gaming laptop under 1200 €", "gaming laptop", 1200.0, []),
    ("I want a gaming laptop, up to 1200 euros", "gaming laptop", 1200.0, []),
    ("used iphone 13 max 400€", "iphone 13", 400.0, ["used"]),
    ("second-hand ps5 under 300 €", "ps5", 300.0, ["used"]),
    ("busco un iphone 13 usado menos de 400 €", "iphone 13", 400.0, ["used"]),
    ("portatil gaming hasta 1200 €", "portatil gaming", 1200.0, []),
    ("new balance 574 under 90 €", "new balance 574", 90.0, []),          # "new" sozinho NÃO é estado: é a marca New Balance
])
def test_o_pedido_entende_ingles_e_espanhol(query, term, max_budget, conds):
    from backend.agents.group1_input.request_parser import parse_request
    r = parse_request(query)
    assert r.term == term and r.max_budget == max_budget and r.conditions == conds


def test_pedido_com_minimo_em_ingles_e_espanhol():
    from backend.agents.group1_input.request_parser import parse_request
    r = parse_request("nuevo portátil más de 500 € hasta 900 €")
    assert r.min_budget == 500.0 and r.max_budget == 900.0 and r.conditions == ["new"]


# ---------- perfil ----------
def test_perfil_guarda_a_lingua_e_recusa_invalidas():
    from backend.services.profile import ProfileError, ProfilePrefs
    assert ProfilePrefs(language="EN").language == "en" and ProfilePrefs().language == ""
    with pytest.raises(ValueError):
        ProfilePrefs(language="fr")
    from backend.db.database import SessionLocal
    from backend.services.profile import update_profile, get_profile
    from backend.db.init_db import ensure_schema
    ensure_schema()
    with SessionLocal() as db:
        update_profile(db, owner="i18n@teste.pt", prefs={"language": "es"}, country="BR", currency="BRL")
        p = get_profile(db, "i18n@teste.pt")
        assert (p.prefs.language, p.country, p.currency) == ("es", "BR", "BRL")
        with pytest.raises(ProfileError):
            update_profile(db, owner="i18n@teste.pt", prefs={"language": "xx"})


def test_todas_as_chaves_de_t_na_interface_existem_nos_catalogos():
    """Todo o t("literal") de frontend/*.py tem tradução em en e es (senão a interface mistura línguas)."""
    import ast
    from pathlib import Path
    from backend.locales.en import CATALOG as EN
    from backend.locales.es import CATALOG as ES
    missing = []
    for f in (Path(__file__).resolve().parent.parent / "frontend").glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if (isinstance(n, ast.Call) and getattr(n.func, "id", None) == "t" and n.args
                    and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
                s = n.args[0].value
                if s not in EN or s not in ES:
                    missing.append((f.name, n.lineno, s[:60]))
    assert not missing, missing


def test_catalogos_en_e_es_tem_as_mesmas_chaves():
    from backend.locales.en import CATALOG as EN
    from backend.locales.es import CATALOG as ES
    assert set(EN) == set(ES)
