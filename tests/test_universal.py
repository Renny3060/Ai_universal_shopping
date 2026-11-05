import json

import pytest

from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.embedded_json import extract_embedded_products
from backend.agents.group2_search.search_discovery import (
    candidate_templates, discover_template, fill, opensearch_url, template_from_form,
    template_from_jsonld, template_from_opensearch,
)
from backend.services import learned_selectors

BASE = "https://loja.example"


def next_page(n=5, **extra):
    products = [{"id": 100 + i, "name": f"Placa Gráfica RTX {4060 + i}", "slug": f"/p/rtx-{i}",
                 "price": {"value": 399.9 + i, "currency": "EUR"}, "image": f"/img/{i}.jpg", **extra} for i in range(n)]
    data = {"props": {"pageProps": {"results": {"hits": products}, "related": [{"name": "Cabo", "price": 5, "url": "/c"}]}}}
    return f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>'


# ---------- JSON embebido ----------
def test_next_data_extrai_a_lista_de_resultados_e_ignora_recomendacoes():
    items = extract_embedded_products(next_page(5), BASE)
    assert len(items) == 5
    assert items[0] == {"external_id": "100", "title": "Placa Gráfica RTX 4060", "url": BASE + "/p/rtx-0",
                        "price": 399.9, "currency": "EUR", "image": BASE + "/img/0.jpg", "in_stock": True}


def test_window_state_e_script_json():
    prods = [{"title": f"Monitor 27 pol {i}", "url": f"/m/{i}", "salePrice": "199,90 €"} for i in range(4)]
    html = f"<script>window.__INITIAL_STATE__ = {json.dumps({'a': {'items': prods}})};</script>"
    items = extract_embedded_products(html, BASE)
    assert len(items) == 4 and items[0]["price"] == 199.9
    html2 = f'<script type="application/json">{json.dumps({"x": prods})}</script>'
    assert len(extract_embedded_products(html2, BASE)) == 4


def test_exige_nome_preco_e_url_e_minimo_de_itens():
    sem_url = [{"name": f"Produto {i}", "price": 10 + i} for i in range(5)]
    sem_preco = [{"name": f"Produto {i}", "url": f"/p/{i}"} for i in range(5)]
    poucos = [{"name": f"Produto {i}", "url": f"/p/{i}", "price": 5} for i in range(2)]
    for lst in (sem_url, sem_preco, poucos):
        assert extract_embedded_products(f'<script type="application/json">{json.dumps(lst)}</script>', BASE) == []


def test_preco_zero_negativo_ou_booleano_nao_conta():
    lst = [{"name": f"Produto {i}", "url": f"/p/{i}", "price": p} for i, p in enumerate([0, -5, True, None, "grátis"])]
    assert extract_embedded_products(f'<script type="application/json">{json.dumps(lst)}</script>', BASE) == []


def test_json_invalido_nao_rebenta():
    assert extract_embedded_products('<script type="application/json">{nope</script><script>window.__X__ = {bad</script>', BASE) == []


def test_indisponivel_e_duplicados():
    lst = [{"name": f"Produto {i}", "url": f"/p/{i % 3}", "price": 9.9, "inStock": False} for i in range(6)]
    items = extract_embedded_products(f'<script type="application/json">{json.dumps(lst)}</script>', BASE)
    assert len(items) == 3 and not items[0]["in_stock"]


# ---------- descoberta da pesquisa ----------
def test_searchaction_no_jsonld():
    html = ('<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@type": "WebSite", "url": BASE,
            "potentialAction": {"@type": "SearchAction", "target": {"@type": "EntryPoint",
            "urlTemplate": BASE + "/pesquisa?term={search_term_string}"}, "query-input": "required name=search_term_string"}}) + "</script>")
    assert template_from_jsonld(html, BASE) == BASE + "/pesquisa?term={q}"
    html2 = html.replace('"target": {"@type": "EntryPoint", "urlTemplate": ', '"target": ').replace('}}, "query-input"', '}, "query-input"')
    assert template_from_jsonld('<script type="application/ld+json">{"potentialAction":{"@type":"SearchAction","target":"/s?q={search_term_string}"}}</script>', BASE) == BASE + "/s?q={q}"


def test_searchaction_dentro_de_grafo_e_lista():
    data = {"@graph": [{"@type": "Organization"}, {"@type": "WebSite", "potentialAction": [
        {"@type": "SearchAction", "target": "https://loja.example/buscar?search={search_term_string}"}]}]}
    assert template_from_jsonld(f'<script type="application/ld+json">{json.dumps(data)}</script>', BASE) == BASE + "/buscar?search={q}"


def test_jsonld_sem_searchaction_ou_invalido():
    assert template_from_jsonld('<script type="application/ld+json">{"@type":"Organization"}</script>', BASE) is None
    assert template_from_jsonld('<script type="application/ld+json">{oops</script>', BASE) is None


def test_opensearch():
    html = '<link rel="search" type="application/opensearchdescription+xml" href="/opensearch.xml" title="Loja">'
    assert opensearch_url(html, BASE) == BASE + "/opensearch.xml"
    xml = ('<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">'
           '<Url type="application/rss+xml" template="https://loja.example/rss?q={searchTerms}"/>'
           '<Url type="text/html" method="get" template="https://loja.example/find?text={searchTerms}"/></OpenSearchDescription>')
    assert template_from_opensearch(xml, BASE) == BASE + "/find?text={q}"
    assert opensearch_url("<html></html>", BASE) is None


def test_formulario_get_com_campos_escondidos():
    html = ('<form role="search" action="/" method="get"><input type="text" name="s">'
            '<input type="hidden" name="post_type" value="product"></form>')
    assert template_from_form(html, BASE) == BASE + "/?s={q}&post_type=product"


def test_formulario_prefere_o_de_pesquisa_e_ignora_post():
    html = ('<form action="/newsletter" method="get"><input type="text" name="email"></form>'
            '<form action="/login" method="post"><input type="text" name="q"></form>'
            '<form class="site-search" action="/catalogsearch/result/"><input type="search" name="query"></form>')
    assert template_from_form(html, BASE) == BASE + "/catalogsearch/result/?query={q}"
    assert template_from_form('<form action="/x" method="post"><input name="q"></form>', BASE) is None


def test_fill_codifica_o_termo():
    assert fill("https://x/s?q={q}", "ssd 1tb") == "https://x/s?q=ssd+1tb"


def _site(pages):
    """fetch falso: devolve o HTML do URL, ou levanta erro (404)."""
    def fetch(url):
        for key, html in pages.items():
            if url.startswith(key):
                return html
        raise OSError("404")
    return fetch


def _count(html):
    return len(extract_embedded_products(html, BASE))


def test_descobre_por_searchaction_e_valida_com_a_pesquisa_real():
    home = '<script type="application/ld+json">{"potentialAction":{"@type":"SearchAction","target":"https://loja.example/q?x={search_term_string}"}}</script>'
    tpl, how, n = discover_template(BASE + "/", "rtx 4060", _site({BASE + "/q?x=rtx+4060": next_page(5), BASE + "/": home}), _count)
    assert (tpl, how, n) == (BASE + "/q?x={q}", "SearchAction", 5)


def test_cai_nos_padroes_comuns_quando_nao_ha_metodo_padrao():
    pages = {BASE + "/search?q=rtx+4060": next_page(4), BASE + "/": "<html><body>sem nada</body></html>"}
    tpl, how, n = discover_template(BASE + "/", "rtx 4060", _site(pages), _count)
    assert (tpl, how, n) == (BASE + "/search?q={q}", "padrão comum", 4)


def test_modelo_anunciado_que_nao_devolve_produtos_e_rejeitado():
    home = '<script type="application/ld+json">{"potentialAction":{"@type":"SearchAction","target":"https://loja.example/q?x={search_term_string}"}}</script>'
    pages = {BASE + "/q?x=": "<html>nada</html>", BASE + "/search?q=rtx+4060": next_page(3), BASE + "/": home}
    tpl, how, _ = discover_template(BASE + "/", "rtx 4060", _site(pages), _count)
    assert tpl == BASE + "/search?q={q}" and how == "padrão comum"


def test_sem_nada_devolve_motivo():
    tpl, why, n = discover_template(BASE + "/", "x", _site({BASE + "/": "<html></html>"}), _count)
    assert tpl is None and n == 0 and "nenhum método" in why
    tpl, why, _ = discover_template(BASE + "/", "x", _site({}), _count)
    assert tpl is None and "inacessível" in why


def test_limite_de_tentativas():
    calls = []

    def fetch(url):
        calls.append(url)
        if url == BASE + "/":
            return "<html></html>"
        raise OSError("404")
    discover_template(BASE + "/", "x", fetch, _count, max_probes=4)
    assert len(calls) == 1 + 4
    assert len(candidate_templates(BASE)) > 10


# ---------- scraper sem seletores: cascata JSON-LD -> JSON embebido -> heurística ----------
CARDS = "<html><body><ul>" + "".join(
    f'<li class="produto-item"><a class="nome" href="/p/{i}">Monitor Gaming {i} 27 polegadas</a>'
    f'<span class="preco">{199 + i},90 €</span></li>' for i in range(8)) + "</ul></body></html>"


@pytest.fixture
def learned(monkeypatch, tmp_path):
    monkeypatch.setattr(learned_selectors, "FILE", tmp_path / "learned.json")
    return tmp_path / "learned.json"


def test_scraper_sem_card_le_json_embebido(learned):
    s = ConfigurableScraper("nextshop", {"base_url": BASE, "search_url": BASE + "/s?q={q}"})
    items = s.parse(next_page(5))
    assert len(items) == 5 and items[0].title == "Placa Gráfica RTX 4060" and items[0].price == 399.9


def test_scraper_sem_card_deteta_cartoes_e_aprende(learned):
    s = ConfigurableScraper("cardshop", {"base_url": BASE, "search_url": BASE + "/s?q={q}"})
    items = s.parse(CARDS)
    assert len(items) == 8 and items[0].price == 199.9 and items[0].url == BASE + "/p/0"
    saved = learned_selectors.get("cardshop")
    assert saved and set(saved) == {"card", "title", "price", "link"}
    # segunda vez: usa os seletores guardados, sem deteção
    again = ConfigurableScraper("cardshop", {"base_url": BASE, "search_url": BASE + "/s?q={q}"})
    assert again.cfg["card"] == saved["card"] and len(again.parse(CARDS)) == 8


def test_scraper_nao_inventa_produtos_em_paginas_sem_listagem(learned):
    s = ConfigurableScraper("vazia", {"base_url": BASE, "search_url": BASE + "/s?q={q}"})
    assert s.parse("<html><body><p>Sem resultados para a sua pesquisa</p><span>12,50 €</span></body></html>") == []
    assert learned_selectors.get("vazia") is None


def test_jsonld_continua_a_ter_prioridade(learned):
    ld = json.dumps({"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "item": {
        "@type": "Product", "name": f"SSD {i}", "url": f"/p/{i}", "offers": {"@type": "Offer", "price": "59.90", "priceCurrency": "EUR"}}}
        for i in range(3)]})
    html = f'<script type="application/ld+json">{ld}</script>' + next_page(5)
    items = ConfigurableScraper("ld", {"base_url": BASE}).parse(html)
    assert [i.title for i in items][:1] == ["SSD 0"] and len(items) == 3


def test_seletores_aprendidos_validacao_e_esquecer(tmp_path):
    f = tmp_path / "l.json"
    learned_selectors.save("a", {"card": "li", "title": "a", "price": ".p"}, path=f)          # incompleto
    assert learned_selectors.get("a", path=f) is None
    learned_selectors.save("a", {"card": "li", "title": "a", "price": ".p", "link": "a"}, path=f)
    assert learned_selectors.get("a", path=f)["card"] == "li"
    assert learned_selectors.forget("a", path=f) and not learned_selectors.forget("a", path=f)
    assert learned_selectors.get("a", path=f) is None


# ---------- sem construir o DOM ----------
def test_script_blocks_e_listagem():
    from backend.agents.group2_search.html_scripts import looks_like_listing, script_blocks
    html = '<script type="application/ld+json">{"a":1}</script><SCRIPT id="x">var y=2;</SCRIPT><p>texto</p>'
    blocks = list(script_blocks(html))
    assert [b[1] for b in blocks] == ['{"a":1}', "var y=2;"] and "ld+json" in blocks[0][0]
    assert looks_like_listing(" ".join(f"{10 + i},90 €" for i in range(5)))
    assert looks_like_listing("$19.99 $29.99 $39.99 $49.99 $59.99") and looks_like_listing("1.299,00 € " * 5)
    assert not looks_like_listing("Página não encontrada. Ver 12,50 € ou 3 itens.")
    assert not looks_like_listing("<p>sem preços</p>")


def test_jsonld_e_json_embebido_nao_constroem_o_dom(monkeypatch):
    import backend.agents.group2_search.embedded_json as ej
    import backend.agents.group2_search.jsonld as jl

    def boom(*a, **k):
        raise AssertionError("não devia construir o DOM")
    monkeypatch.setattr(jl, "BeautifulSoup", boom)
    monkeypatch.setattr(ej, "BeautifulSoup", boom)
    ld = json.dumps({"@type": "Product", "name": "SSD", "url": "/p/1", "offers": {"price": "9.9", "priceCurrency": "EUR"}})
    assert len(jl.extract_products(f'<script type="application/ld+json">{ld}</script>', BASE)) == 1
    assert len(ej.extract_embedded_products(next_page(5), BASE)) == 5


def test_pagina_sem_precos_suficientes_nao_chama_a_deteccao_de_cartoes(monkeypatch, learned):
    import backend.agents.group2_search.configurable_scraper as cs
    monkeypatch.setattr(cs, "propose", lambda *a, **k: (_ for _ in ()).throw(AssertionError("deteção desnecessária")))
    s = ConfigurableScraper("semprecos", {"base_url": BASE})
    assert s.parse("<html><body><p>Erro 404</p><span>9,99 €</span></body></html>") == []
