import pytest

from backend.agents.group2_search import aggregator, base_scraper
from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.probe import probe_site
from backend.services import robots
from backend.services.robots import RobotsDisallowed, RobotsPolicy

SHOP = "https://loja.example"
ROBOTS = """User-agent: *
Disallow: /search
Disallow: /checkout/
Allow: /search/public

User-agent: UniversalShoppingBot
Disallow: /private
"""


def policy(status=200, text=ROBOTS, counter=None):
    def fetch(url):
        if counter is not None:
            counter.append(url)
        return status, text
    return RobotsPolicy(fetcher=fetch)


def test_aplica_as_regras_do_ficheiro():
    p = policy(text="User-agent: *\nDisallow: /search\nDisallow: /checkout/\nAllow: /search/public\n")
    assert not p.allowed(f"{SHOP}/search?q=ssd") and not p.allowed(f"{SHOP}/checkout/pay")
    assert p.allowed(f"{SHOP}/produtos/ssd") and p.allowed(f"{SHOP}/search/public/x")


def test_regras_especificas_do_nosso_robo_mandam_sobre_as_gerais():
    p = policy()
    assert p.allowed(f"{SHOP}/search?q=x")                    # o grupo UniversalShoppingBot não proíbe /search
    assert not p.allowed(f"{SHOP}/private/x")


def test_sem_robots_txt_ou_inacessivel_pelo_rfc():
    for status in (404, 410, 401, 403):
        assert policy(status, "").allowed(f"{SHOP}/search?q=x"), status                 # 4xx: indisponível -> permitido
    for status in (500, 502, 503, None):
        assert not policy(status, "").allowed(f"{SHOP}/qualquer"), status               # 5xx/falha: não se assume permissão


def test_inalcancavel_so_dura_alguns_minutos():
    t = [0.0]
    answers = [(503, ""), (200, "User-agent: *\nAllow: /")]
    p = RobotsPolicy(fetcher=lambda u: answers.pop(0), clock=lambda: t[0])
    assert not p.allowed(f"{SHOP}/x")
    t[0] = robots.RETRY_AFTER_S - 1
    assert not p.allowed(f"{SHOP}/x")                          # ainda em espera: nem volta a perguntar
    t[0] = robots.RETRY_AFTER_S + 1
    assert p.allowed(f"{SHOP}/x")                              # voltou a perguntar e já permite


def test_cache_por_origem_e_expiracao():
    calls, t = [], [0.0]
    p = RobotsPolicy(fetcher=lambda u: (calls.append(u) or (200, "User-agent: *\nDisallow: /a")), clock=lambda: t[0])
    for path in ("/x", "/y", "/a"):
        p.allowed(f"{SHOP}{path}")
    assert calls == [f"{SHOP}/robots.txt"]                      # um só pedido para a mesma loja
    p.allowed("https://outra.example/x")
    assert len(calls) == 2                                      # outra origem: outro pedido
    t[0] = robots.TTL_S + 1
    p.allowed(f"{SHOP}/x")
    assert len(calls) == 3                                      # passou o TTL: volta a ler


def test_esquema_e_hostname_invalidos():
    p = policy()
    for bad in ("ftp://x.com/a", "javascript:alert(1)", "/relativo", "", "https://"):
        assert not p.allowed(bad)


def test_o_ficheiro_e_lido_da_mesma_origem_http_ou_https():
    calls = []
    p = policy(counter=calls)
    p.allowed("http://loja.example/x")
    p.allowed("https://loja.example/x")
    assert calls == ["http://loja.example/robots.txt", "https://loja.example/robots.txt"]


def test_agente_configuravel(monkeypatch):
    monkeypatch.setattr(robots.settings, "scraper_user_agent", "MeuSite/2.1 (+https://meusite.pt)")
    assert robots.agent_token() == "MeuSite" and robots.agent_string().startswith("MeuSite/2.1")
    p = policy(text="User-agent: MeuSite\nDisallow: /\n\nUser-agent: *\nAllow: /\n")
    assert not p.allowed(f"{SHOP}/x")                           # a regra do nosso nome mandou


# ---------- guarda e integração ----------
@pytest.fixture
def respeita(monkeypatch):
    monkeypatch.setattr(robots.settings, "respect_robots", True)
    pol = RobotsPolicy(fetcher=lambda u: (200, "User-agent: *\nDisallow: /search\n"))
    monkeypatch.setattr(robots, "policy", pol)
    return pol


def test_guarda_desligada_nao_pergunta_nada(monkeypatch):
    monkeypatch.setattr(robots.settings, "respect_robots", False)
    monkeypatch.setattr(robots, "policy", RobotsPolicy(fetcher=lambda u: pytest.fail("não devia ler o robots.txt")))
    robots.guard(f"{SHOP}/search?q=x")


def test_guarda_ligada_bloqueia_so_o_proibido(respeita):
    robots.guard(f"{SHOP}/produto/1")
    with pytest.raises(RobotsDisallowed) as e:
        robots.guard(f"{SHOP}/search?q=x")
    assert "robots.txt" in str(e.value) and e.value.url.endswith("q=x")


CFG = {"search_url": SHOP + "/search?q={q}", "base_url": SHOP, "card": "div.c", "title": "h3", "price": ".p", "link": "a"}


def test_scraper_nao_abre_a_pagina_proibida(respeita, monkeypatch):
    monkeypatch.setattr(base_scraper, "get_cached", lambda k: None)
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: pytest.fail("abriu uma página proibida"))
    monkeypatch.setattr(base_scraper, "fetch_http", lambda *a, **k: pytest.fail("pediu uma página proibida"))
    with pytest.raises(RobotsDisallowed):
        ConfigurableScraper("loja", CFG).search("ssd")


def test_scraper_funciona_se_o_robots_permite(monkeypatch):
    monkeypatch.setattr(robots.settings, "respect_robots", True)
    monkeypatch.setattr(robots, "policy", RobotsPolicy(fetcher=lambda u: (404, "")))
    monkeypatch.setattr(base_scraper, "get_cached", lambda k: None)
    monkeypatch.setattr(base_scraper, "set_cached", lambda *a, **k: None)
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: '<div class="c"><h3>SSD</h3><span class="p">9,90 €</span><a href="/1">x</a></div>')
    assert len(ConfigurableScraper("loja", CFG).search("ssd")) == 1


def test_agregador_mostra_a_mensagem_e_nao_conta_como_avaria(respeita, monkeypatch):
    monkeypatch.setitem(aggregator.STORES, "loja_robots", {**CFG, "country": "PT"})
    monkeypatch.setattr(base_scraper, "get_cached", lambda k: None)
    recorded = []
    monkeypatch.setattr(aggregator.store_health, "record", lambda *a, **k: recorded.append(a))
    res, errors = aggregator.search_all("ssd", stores=["loja_robots"], save=False, use_cache=False, time_budget=None)
    assert res == [] and errors == {"loja_robots": aggregator.ROBOTS_MSG} and recorded == []      # não vai para a lista de lojas avariadas


def test_sondagem_nao_pede_paginas_proibidas(respeita):
    asked = []

    def http(url, country="PT", timeout=None, headers=None):
        asked.append(url)
        raise OSError("sem rede")
    probe_site("Loja", SHOP, "PT", "Hardware", term="ssd", http=http, apis_only=True)
    assert not any("/search" in u for u in asked)                            # os caminhos proibidos nem foram tentados


# ---------- interpretador RFC 9309 (o urllib.robotparser não faz curingas nem regra mais específica) ----------
from backend.services.robots import RobotRules  # noqa: E402


def can(text, url, agent="UniversalShoppingBot"):
    return RobotRules.parse(text, agent).can_fetch(url)


def test_curingas_e_fim_de_url():
    t = "User-agent: *\nDisallow: /*?q=\nDisallow: /*.pdf$\nDisallow: /a*b/c\n"
    assert not can(t, f"{SHOP}/search?q=ssd") and not can(t, f"{SHOP}/x?q=1")                   # o python deixaria passar (trata "*" à letra)
    assert not can(t, f"{SHOP}/docs/manual.pdf") and can(t, f"{SHOP}/docs/manual.pdf.html")       # $ = só no fim
    assert not can(t, f"{SHOP}/aXXb/c") and can(t, f"{SHOP}/aXXb/d") and can(t, f"{SHOP}/produto?ref=1")


def test_regra_mais_especifica_ganha_e_empate_e_allow():
    t = "User-agent: *\nDisallow: /search\nAllow: /search/public\n"
    assert not can(t, f"{SHOP}/search?q=x") and can(t, f"{SHOP}/search/public/x")                # Allow mais longo vence, qualquer que seja a ordem
    inv = "User-agent: *\nAllow: /search/public\nDisallow: /search\n"
    assert can(inv, f"{SHOP}/search/public/x")
    tie = "User-agent: *\nDisallow: /p\nAllow: /p\n"
    assert can(tie, f"{SHOP}/p")                                                                  # empate: Allow


def test_grupo_especifico_substitui_o_geral_e_varios_agentes_no_mesmo_grupo():
    t = "User-agent: *\nDisallow: /\n\nUser-agent: GoogleBot\nUser-agent: UniversalShoppingBot\nAllow: /\nDisallow: /admin\n"
    assert can(t, f"{SHOP}/qualquer") and not can(t, f"{SHOP}/admin/x")
    assert not can(t, f"{SHOP}/qualquer", agent="OutroRobo")                                      # sem grupo próprio: aplica "*"


def test_sem_grupo_aplicavel_permite_tudo_e_disallow_vazio_nao_proibe():
    assert can("User-agent: GoogleBot\nDisallow: /\n", f"{SHOP}/x")
    assert can("User-agent: *\nDisallow:\n", f"{SHOP}/x") and can("", f"{SHOP}/x")


def test_comentarios_maiusculas_e_linhas_estranhas():
    t = "# robots\nUSER-AGENT: *   # todos\nDISALLOW: /privado # não entrar\nSitemap: https://x/s.xml\nCrawl-delay: 10\nlixo sem dois pontos\n"
    assert not can(t, f"{SHOP}/privado/a") and can(t, f"{SHOP}/publico")


def test_a_query_conta_para_a_regra():
    t = "User-agent: *\nDisallow: /search?\n"
    assert not can(t, f"{SHOP}/search?q=ssd") and can(t, f"{SHOP}/search")
    assert can("User-agent: *\nDisallow: /p/1$\n", f"{SHOP}/p/10") and not can("User-agent: *\nDisallow: /p/1$\n", f"{SHOP}/p/1")


def test_caracteres_especiais_do_regex_no_padrao_sao_literais():
    t = "User-agent: *\nDisallow: /a+b(c)[d].html\n"
    assert not can(t, f"{SHOP}/a+b(c)[d].html") and can(t, f"{SHOP}/aab(c)[d]xhtml")


def test_cache_de_origens_tem_tecto(monkeypatch):
    from backend.services import robots as rb
    monkeypatch.setattr(rb, "MAX_ORIGINS", 5)
    pol = rb.RobotsPolicy(fetcher=lambda url: (404, ""))
    for i in range(20):
        assert pol.allowed(f"https://loja{i}.example/x")
    assert len(pol._cache) <= 5
