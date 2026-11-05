import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.agents.group2_search import top_sites as ts
from backend.agents.group2_search.top_sites import TopSite, filter_sites, in_app_status, load_top_sites, search_link, slugify

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "frontend"))
import ui  # noqa: E402


@pytest.fixture(scope="module")
def sites():
    return load_top_sites()


# ---------- o catálogo ----------
def test_catalogo_tem_pelo_menos_100_lojas_validas(sites):
    assert len(sites) >= 100
    assert [s.rank for s in sites] == sorted(s.rank for s in sites)
    assert len({s.rank for s in sites}) == len(sites)                    # sem ranks repetidos


def test_dominios_unicos_e_modelos_https_com_marcador(sites):
    assert len({s.domain for s in sites}) == len(sites)
    for s in sites:
        assert urlsplit(s.search).scheme == "https" and ("{q}" in s.search or "{slug}" in s.search), s.name
        assert s.country.isalpha() and len(s.country) == 2 and s.cat in ts.CATEGORIES, s.name


def test_o_dominio_do_modelo_e_o_da_loja(sites):
    """O link de pesquisa tem de levar ao site da própria loja (um erro de escrita no catálogo não pode desviar o utilizador)."""
    for s in sites:
        host = urlsplit(s.search).hostname or ""
        core = s.domain.split(".")[0]
        assert core in host or host.endswith(s.domain), f"{s.name}: {host} vs {s.domain}"


def test_cobre_as_regioes_e_as_gigantes(sites):
    regions = {s.region for s in sites}
    assert {"PT", "EU", "US", "WORLD"} <= regions
    names = " ".join(s.name for s in sites)
    for big in ("Amazon US", "Alibaba", "Taobao", "Walmart", "eBay", "AliExpress", "Mercado Livre", "Rakuten", "Shopee", "Flipkart", "Coupang", "Zalando"):
        assert big in names, big


# ---------- ligações ----------
def test_slug():
    assert slugify("Capacete de Moto!") == "capacete-de-moto" and slugify("Televisão 4K") == "televisao-4k" and slugify("  ") == ""


def test_link_com_q_e_com_slug():
    amazon = TopSite(1, "Amazon", "amazon.com", "US", "ge", "https://www.amazon.com/s?k={q}")
    assert search_link(amazon, "ssd 1tb & mais") == "https://www.amazon.com/s?k=ssd+1tb+%26+mais"
    shein = TopSite(2, "Shein", "shein.com", "US", "mo", "https://www.shein.com/pdsearch/{slug}/")
    assert search_link(shein, "Vestido Verão") == "https://www.shein.com/pdsearch/vestido-verao/"


def test_termo_vazio_leva_a_pagina_inicial_e_o_termo_nao_parte_o_url():
    s = TopSite(1, "X", "loja.com", "US", "ge", "https://www.loja.com/s?q={q}")
    assert search_link(s, "") == "https://loja.com/" == search_link(s, "   ")
    evil = search_link(s, 'x"><script>alert(1)</script>&redirect=https://evil.com')
    assert "<" not in evil and '"' not in evil and parse_qs(urlsplit(evil).query)["q"][0].startswith('x"><script>')   # codificado, não injetado
    assert urlsplit(evil).hostname == "www.loja.com"


def test_todos_os_links_gerados_ficam_no_site_da_loja(sites):
    for s in sites:
        link = search_link(s, "termo de teste")
        host = urlsplit(link).hostname or ""
        assert (s.domain.split(".")[0] in host), (s.name, link)


# ---------- estado e filtros ----------
def test_estado_na_app(sites):
    stores = {"steam": {"base_url": "https://store.steampowered.com"}, "pcdiga": {"base_url": "https://www.pcdiga.com"},
              "amazon_es": {"base_url": "https://www.amazon.es"}}
    by = {s.domain: in_app_status(s, stores) for s in sites}
    assert by["store.steampowered.com"] == "app" and by["amazon.es"] == "app" and by["amazon.com"] == "link" and by["walmart.com"] == "link"
    assert in_app_status(sites[0], {}) == "link"


def test_filtros(sites):
    pt = filter_sites(sites, regions=["PT"])
    assert pt and all(s.region == "PT" for s in pt)
    moda = filter_sites(sites, categories=["mo"])
    assert any(s.cat == "mo" for s in moda) and any(s.cat == "ge" for s in moda)           # as gerais servem qualquer categoria
    assert not any(s.cat == "hw" for s in moda)
    assert [s.name for s in filter_sites(sites, text="amazon alem")] == ["Amazon Alemanha"] and any("Alemanha" in s.name for s in filter_sites(sites, text="alemanha"))
    assert filter_sites(sites) == sites


def test_ficheiro_invalido_ignora_linhas_ma(tmp_path):
    f = tmp_path / "t.csv"
    f.write_text("rank,name,domain,country,cat,search\n1,Boa,boa.com,US,ge,https://boa.com/s?q={q}\n"
                 "x,RankMau,a.com,US,ge,https://a.com/s?q={q}\n2,SemMarcador,b.com,US,ge,https://b.com/s\n"
                 "3,Http,c.com,US,ge,http://c.com/s?q={q}\n4,,,US,ge,https://d.com/s?q={q}\n", encoding="utf-8")
    assert [s.name for s in load_top_sites(f)] == ["Boa"]


def test_dns_com_variante_www(monkeypatch):
    def fake(host, port):
        if host == "www.so-com-www.com":
            return [("x",)]
        if host == "existe.com":
            return [("x",)]
        raise OSError("nxdomain")
    monkeypatch.setattr(ts.socket, "getaddrinfo", fake)
    sites = [TopSite(1, "A", "existe.com", "US", "ge", "https://existe.com/s?q={q}"), TopSite(2, "B", "so-com-www.com", "US", "ge", "https://x.com/?q={q}"),
             TopSite(3, "C", "morto.com", "US", "ge", "https://morto.com/?q={q}")]
    assert ts.check_domains(sites) == {"existe.com": True, "so-com-www.com": True, "morto.com": False}


# ---------- apresentação segura ----------
def test_grelha_html_escapa_e_recusa_links_perigosos():
    html = ui.sites_grid_html([
        {"rank": 1, "name": "<script>x</script>", "country": "US", "category": "Geral", "href": "https://amazon.com/s?k=a", "status": "link"},
        {"rank": 2, "name": "Má", "country": "US", "category": "Geral", "href": "javascript:alert(1)", "status": "link"},
        {"rank": 3, "name": "Na app", "country": "PT", "category": "Moda", "href": "https://x.pt/?q=1", "status": "app"}])
    assert "<script>" not in html and "&lt;script&gt;" in html and "javascript:" not in html
    assert html.count('class="uas-site"') == 2 and 'class="uas-site off"' in html
    assert 'rel="noopener noreferrer nofollow"' in html and "Resultados aqui" in html and "Abre a pesquisa no site" in html
    assert ui.sites_grid_html([]) == '<div class="uas-sites"></div>'


def test_servico_parcial_nao_conta_como_a_loja_principal(sites):
    stores = {"itunes": {"base_url": "https://apps.apple.com", "partial": True}, "aliexpress": {"base_url": "https://pt.aliexpress.com"}}
    by = {s.domain: in_app_status(s, stores) for s in sites}
    assert by["apple.com"] == "link" and by["aliexpress.com"] == "app"          # subdomínio de idioma conta; App Store não
