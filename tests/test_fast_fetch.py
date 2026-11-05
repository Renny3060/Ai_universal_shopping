import httpx
import pytest

from backend.agents.group2_search import base_scraper, http_fetch
from backend.agents.group2_search.anti_block import ACCEPT_LANGUAGE, USER_AGENTS, browser_headers
from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.http_fetch import HttpFetchError, fetch_http
from backend.services import fetch_mode

CFG = {"search_url": "https://shop.test/s?q={q}", "base_url": "https://shop.test", "card": "div.card",
       "title": "h3", "price": ".p", "link": "a", "country": "PT"}
GOOD = "<html><body>" + "".join(
    f'<div class="card"><h3>SSD {n}</h3><span class="p">59,90 €</span><a href="/{n}">x</a></div>' for n in range(3)
) + "<p>" + "x" * 1600 + "</p></body></html>"


# ---------- cabeçalhos coerentes ----------
def test_user_agents_sao_todos_chromium():
    assert all("Chrome/" in ua and "Firefox" not in ua for ua in USER_AGENTS)


def test_cabecalhos_coerentes_com_ua_e_pais():
    ua = USER_AGENTS[0]
    h = browser_headers("DE", ua)
    assert h["User-Agent"] == ua
    assert f'v="{ua.split("Chrome/")[1].split(".")[0]}"' in h["sec-ch-ua"]
    assert h["Accept-Language"].startswith("de-DE")
    assert browser_headers("XX")["Accept-Language"] == "en-US,en;q=0.9"      # país desconhecido
    assert "Microsoft Edge" in browser_headers("PT", USER_AGENTS[-1])["sec-ch-ua"]
    assert set(ACCEPT_LANGUAGE) >= {"PT", "ES", "FR", "DE", "US", "GB"}


# ---------- fetch_http ----------
def _mock(monkeypatch, status=200, text=GOOD, ctype="text/html; charset=utf-8", exc=None):
    def handler(request):
        if exc:
            raise exc
        return httpx.Response(status, text=text, headers={"content-type": ctype})
    monkeypatch.setattr(http_fetch, "_client", httpx.Client(transport=httpx.MockTransport(handler)))


def test_fetch_http_devolve_html(monkeypatch):
    _mock(monkeypatch)
    assert "SSD 0" in fetch_http("https://shop.test/s?q=ssd")


@pytest.mark.parametrize("kwargs,msg", [
    ({"status": 403}, "403"), ({"status": 503}, "503"), ({"text": "<html>curto</html>"}, "pequena"),
    ({"ctype": "image/png"}, "tipo inesperado"),
    ({"text": "<title>Just a moment...</title>" + "x" * 2000}, "bloqueio"),
    ({"exc": httpx.ConnectTimeout("lento")}, "ConnectTimeout"),
])
def test_fetch_http_recusa_o_que_nao_serve(monkeypatch, kwargs, msg):
    _mock(monkeypatch, **kwargs)
    with pytest.raises(HttpFetchError, match=msg):
        fetch_http("https://shop.test/s?q=ssd")


# ---------- memória de modos ----------
def test_memoria_de_modos(tmp_path):
    f = tmp_path / "m.json"
    assert fetch_mode.should_try_http("x", path=f) and fetch_mode.mode_of("x", path=f) == "desconhecido"
    for _ in range(fetch_mode.FAILS_TO_SKIP):
        fetch_mode.record("x", False, now=1000, path=f)
    assert not fetch_mode.should_try_http("x", now=1000 + 60, path=f)
    assert fetch_mode.mode_of("x", path=f) == "browser"
    assert fetch_mode.should_try_http("x", now=1000 + fetch_mode.PROBE_AFTER_S + 1, path=f)   # volta a testar
    fetch_mode.record("x", True, now=2000, path=f)
    assert fetch_mode.should_try_http("x", path=f) and fetch_mode.mode_of("x", path=f) == "http"


def test_um_sucesso_protege_de_falhas_isoladas(tmp_path):
    f = tmp_path / "m.json"
    fetch_mode.record("y", True, path=f)
    for _ in range(2):
        fetch_mode.record("y", False, path=f)
    assert fetch_mode.should_try_http("y", path=f)


# ---------- integração no scraper ----------
@pytest.fixture
def scraper(monkeypatch, tmp_path):
    monkeypatch.setattr(base_scraper, "HTTP_FIRST", True)
    monkeypatch.setattr(fetch_mode, "FILE", tmp_path / "modes.json")
    monkeypatch.setattr(fetch_mode, "_cache", None)
    monkeypatch.setattr(base_scraper, "get_cached", lambda k: None)
    monkeypatch.setattr(base_scraper, "set_cached", lambda *a, **k: None)
    return ConfigurableScraper("shop", CFG), {"http": 0}


def _blocked(calls):
    def blocked(url, c):
        calls["http"] += 1
        raise HttpFetchError("HTTP 403", 403)
    return blocked


def test_http_serve_e_o_browser_nao_e_usado(monkeypatch, scraper):
    s, calls = scraper

    def ok(url, c):
        calls["http"] += 1
        return GOOD
    monkeypatch.setattr(base_scraper, "fetch_http", ok)
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: pytest.fail("browser usado sem necessidade"))
    items = s.search("ssd")
    assert len(items) == 3 and calls["http"] == 1
    assert fetch_mode.mode_of("shop") == "http"


def test_http_bloqueado_cai_no_browser(monkeypatch, scraper):
    s, calls = scraper
    monkeypatch.setattr(base_scraper, "fetch_http", _blocked(calls))
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: GOOD)
    assert len(s.search("ssd")) == 3


def test_apos_falhas_seguidas_deixa_de_tentar_http(monkeypatch, scraper):
    s, calls = scraper
    monkeypatch.setattr(base_scraper, "fetch_http", _blocked(calls))
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: GOOD)
    for _ in range(6):
        s.search("ssd", use_cache=False)
    assert calls["http"] == fetch_mode.FAILS_TO_SKIP          # 3 tentativas e pára


def test_loja_marcada_fetch_browser_nunca_tenta_http(monkeypatch, scraper):
    s = ConfigurableScraper("shop", {**CFG, "fetch": "browser"})
    monkeypatch.setattr(base_scraper, "fetch_http", lambda *a: pytest.fail("HTTP tentado"))
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: GOOD)
    assert len(s.search("ssd")) == 3


def test_loja_marcada_fetch_http_nunca_usa_browser(monkeypatch, scraper):
    _, calls = scraper
    s = ConfigurableScraper("shop", {**CFG, "fetch": "http"})
    monkeypatch.setattr(base_scraper, "fetch_http", _blocked(calls))
    monkeypatch.setattr(base_scraper, "fetch_html", lambda *a, **k: pytest.fail("browser usado"))
    assert s.search("ssd") == []
