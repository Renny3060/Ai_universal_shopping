import json

import pytest

from backend.agents.group2_search import probe as pr
from backend.agents.group2_search.http_fetch import HttpFetchError
from backend.agents.group2_search.probe import (
    ACTIVE, BLOCKED, NO_SEARCH, UNKNOWN_CURRENCY, UNREACHABLE, currency_ok, probe_site, relevant_count, term_words,
)
from backend.schemas.product import ProductResult
from backend.services import learned_selectors

BASE = "https://loja.example"
HOME_SA = ('<html><script type="application/ld+json">{"potentialAction":{"@type":"SearchAction",'
           '"target":"https://loja.example/q?x={search_term_string}"}}</script></html>')


def results_page(term_word="SSD", n=5):
    items = [{"name": f"{term_word} Kingston {i} 1TB", "url": f"/p/{i}", "price": 59.9 + i} for i in range(n)]
    return f'<html><script type="application/json">{json.dumps({"hits": items})}</script></html>'


def site(pages):
    def fetch(url, country="PT", timeout=None):
        for key, html in pages.items():
            if url.startswith(key):
                return html
        raise HttpFetchError("HTTP 404", 404)
    return fetch


@pytest.fixture(autouse=True)
def _learned(monkeypatch, tmp_path):
    monkeypatch.setattr(learned_selectors, "FILE", tmp_path / "l.json")


def test_palavras_e_relevancia():
    assert term_words("SSD 1TB") == ["ssd", "1tb"]
    mk = lambda t: ProductResult(store="x", external_id=t, title=t, url="https://x/" + t, price=1)
    assert relevant_count([mk("Disco SSD Samsung"), mk("Cabo HDMI"), mk("Cartão 1TB")], "ssd 1tb") == 2
    assert relevant_count([mk("qualquer")], "") == 1


def test_moeda():
    assert currency_ok("PT") == "EUR" and currency_ok("US") == "USD" and currency_ok("GB") == "GBP"
    assert currency_ok("AE") is None and currency_ok("XX") is None
    assert currency_ok("AE", "aed") == "AED"


def test_loja_ativa_por_searchaction_via_http():
    r = probe_site("Loja", BASE, "PT", "Hardware e Informática", http=site({BASE + "/q?x=ssd": results_page(), BASE: HOME_SA}))
    assert r.state == ACTIVE and r.mode == "http" and r.how == "SearchAction" and r.n_products == 5
    assert r.cfg["search_url"] == BASE + "/q?x={q}" and r.cfg["country"] == "PT" and r.cfg["currency"] == "EUR"
    assert r.cfg["verticals"] == ["tech"] and r.cfg["region"] == "PT" and "fetch" not in r.cfg


def test_loja_dos_eua_fica_extra_ue_em_usd():
    r = probe_site("Shop", BASE, "US", "Eletrónica", http=site({BASE + "/q?x=television": results_page("Television"), BASE: HOME_SA}))
    assert r.state == ACTIVE and r.cfg["currency"] == "USD" and r.cfg["region"] == "NON_EU"


def test_resultados_que_ignoram_a_pesquisa_nao_contam():
    # a pesquisa devolve sempre os mesmos destaques, sem a palavra pedida
    r = probe_site("Loja", BASE, "PT", "Hardware e Informática", http=site({BASE: HOME_SA, BASE + "/q?x=": results_page("Cadeira"),
                                                                               BASE + "/search": results_page("Cadeira")}))
    assert r.state == NO_SEARCH


def test_loja_com_pesquisa_em_javascript_ativa_com_browser():
    # a página inicial abre por HTTP, mas a listagem da pesquisa só aparece depois do JavaScript correr
    http = site({BASE + "/q?x=": "<html>a carregar...</html>", BASE: HOME_SA})
    pages = {BASE + "/q?x=ssd": results_page(), BASE: HOME_SA}
    r = probe_site("Loja", BASE, "PT", "Hardware e Informática", http=http, browser_fetch=lambda u: site(pages)(u))
    assert r.state == ACTIVE and r.mode == "browser" and r.cfg["fetch"] == "browser"


def test_loja_que_recusa_http_nao_e_contornada_com_browser():
    def http(url, country="PT", timeout=None):
        raise HttpFetchError("HTTP 403", 403)
    asked = []
    pages = {BASE + "/q?x=ssd": results_page(), BASE: HOME_SA}

    def browser(u):
        asked.append(u)
        return site(pages)(u)
    r = probe_site("Loja", BASE, "PT", "Hardware e Informática", http=http, browser_fetch=browser)
    assert r.state == BLOCKED and asked == []


def test_bloqueada_quando_nem_o_browser_ajuda():
    def http(url, country="PT", timeout=None):
        raise HttpFetchError("HTTP 403", 403)

    def browser(url):
        raise TimeoutError("bloqueado")
    r = probe_site("Loja", BASE, "PT", "Hardware e Informática", http=http, browser_fetch=browser)
    assert r.state == BLOCKED
    # sem browser disponível também fica "bloqueada", com o motivo
    r2 = probe_site("Loja", BASE, "PT", "Hardware e Informática", http=http)
    assert r2.state == BLOCKED and "403" in r2.detail


def test_inacessivel_e_sem_pesquisa():
    def down(url, country="PT", timeout=None):
        raise HttpFetchError("ConnectError: dns", None)
    assert probe_site("Loja", BASE, "PT", "Hardware", http=down).state == UNREACHABLE
    assert probe_site("Loja", BASE, "PT", "Hardware", http=site({BASE: "<html>vazio</html>" + "x" * 2000})).state == NO_SEARCH


def test_moeda_desconhecida_nao_ativa():
    r = probe_site("Souq", "https://souq.example", "AE", "Eletrónica", http=lambda u, c="PT", t=None: pytest.fail("não devia pedir nada"))
    assert r.state == UNKNOWN_CURRENCY


def test_dominio_sem_esquema():
    r = probe_site("Loja", "loja.example", "PT", "Hardware", http=site({BASE + "/q?x=ssd": results_page(), BASE: HOME_SA}))
    assert r.state == ACTIVE and r.base_url == BASE


def test_mentions_term_poupa_paginas_irrelevantes():
    from backend.agents.group2_search.probe import mentions_term
    assert mentions_term("<h1>Resultados para SSD 1TB</h1>", "ssd 1tb")
    assert mentions_term("<p>SSD Kingston</p><p>capacidade 1TB</p>", "ssd 1tb")          # palavras separadas
    assert mentions_term("<h1>Televisão</h1>", "televisão") and mentions_term("<h1>Televisao</h1>", "televisão")
    assert not mentions_term("<h1>Página não encontrada</h1>", "ssd 1tb")
    assert not mentions_term("<p>SSD em promoção</p>", "ssd 1tb")                         # falta 1tb
    assert mentions_term("<p>qualquer</p>", "")


def test_tenta_a_variante_com_ou_sem_www():
    from backend.agents.group2_search.probe import toggle_www
    assert toggle_www("https://www.loja.pt/") == "https://loja.pt/" and toggle_www("https://loja.pt/x") == "https://www.loja.pt/x"
    calls = []

    def http(url, country="PT", timeout=None, headers=None):
        calls.append(url)
        if "://www." in url:
            raise HttpFetchError("ConnectError: dns", None)           # só o apex existe
        if "wp-json" in url:
            return json.dumps([{"id": i, "name": f"SSD {i}", "permalink": f"/p/{i}", "prices": {"price": "5990", "currency_code": "EUR",
                                "currency_minor_unit": 2}} for i in range(4)])
        return "<html>" + "x" * 2000 + "</html>"
    r = probe_site("Loja", "https://www.loja.pt/", "PT", "Hardware", term="ssd", http=http)
    assert r.state == ACTIVE and r.base_url == "https://loja.pt/" and r.cfg["base_url"] == "https://loja.pt"


def test_403_na_pagina_inicial_nao_tenta_outra_variante_mas_tenta_a_api():
    calls = []

    def http(url, country="PT", timeout=None, headers=None):
        calls.append(url)
        if "wp-json" in url:
            return json.dumps([{"id": i, "name": f"SSD {i}", "permalink": f"/p/{i}", "prices": {"price": "5990", "currency_code": "EUR",
                                "currency_minor_unit": 2}} for i in range(4)])
        raise HttpFetchError("HTTP 403", 403)
    r = probe_site("Loja", "https://www.loja.pt/", "PT", "Hardware", term="ssd", http=http)
    assert r.state == ACTIVE and r.how == "API woocommerce"
    assert not any(u.startswith("https://loja.pt") for u in calls)          # 403: sem variante sem www


def test_apis_only_mantem_o_estado_de_bloqueada():
    def http(url, country="PT", timeout=None, headers=None):
        raise HttpFetchError("HTTP 403", 403)
    assert probe_site("Loja", "https://loja.pt/", "PT", "Hardware", http=http, apis_only=True).state == BLOCKED
