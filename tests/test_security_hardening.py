"""Correções da auditoria de segurança: SSRF (também pelo browser), redirecionamentos, segredo do cookie de sessão e PATCH /profile."""
import httpx
import pytest

from backend.agents.group2_search import base_scraper, browser, http_fetch, product_page
from backend.agents.group2_search.http_fetch import BlockedHostError, HttpFetchError
from backend.services import site_security
from backend.services.site_security import host_is_public, is_public_ip


# ---------- endereços públicos ----------
@pytest.mark.parametrize("ip,ok", [
    ("8.8.8.8", True), ("2606:4700:4700::1111", True),
    ("127.0.0.1", False), ("10.0.0.5", False), ("192.168.1.1", False), ("169.254.169.254", False), ("100.64.0.1", False), ("::1", False),
    ("fc00::1", False), ("::ffff:127.0.0.1", False), ("::ffff:10.0.0.1", False),
    ("64:ff9b::7f00:1", False), ("64:ff9b::a00:1", False),          # NAT64 para 127.0.0.1 e 10.0.0.1
    ("2002:7f00:1::", False), ("2002:a9fe:a9fe::", False),            # 6to4 para 127.0.0.1 e 169.254.169.254
    ("64:ff9b::808:808", True),                                       # NAT64 para 8.8.8.8: público
])
def test_is_public_ip(ip, ok):
    assert is_public_ip(ip) is ok


def test_host_is_public_exige_que_todos_os_enderecos_sejam_publicos(monkeypatch):
    site_security._host_cache.clear()
    table = {"loja.pt": ["8.8.8.8"], "interno.pt": ["10.0.0.7"], "misto.pt": ["8.8.8.8", "127.0.0.1"], "nada.pt": []}
    monkeypatch.setattr(site_security, "_resolve", lambda h: table[h])
    assert host_is_public("loja.pt") and not host_is_public("interno.pt") and not host_is_public("misto.pt") and not host_is_public("nada.pt")
    assert host_is_public("8.8.8.8") and not host_is_public("127.0.0.1") and not host_is_public("[::1]") and not host_is_public("")

    def boom(host):
        raise OSError("sem DNS")

    monkeypatch.setattr(site_security, "_resolve", boom)
    site_security._host_cache.clear()
    assert not host_is_public("falha.pt")                          # DNS a falhar = recusa, nunca "talvez"


# ---------- httpx: o bloqueio de SSRF é um erro à parte ----------
def test_fetch_http_para_endereco_interno_levanta_blocked_host(monkeypatch):
    monkeypatch.setattr(http_fetch, "host_is_public", lambda h: False)
    monkeypatch.setattr(http_fetch, "_client", None)
    with pytest.raises(BlockedHostError):
        http_fetch.fetch_http("http://127.0.0.1:8501/")
    assert issubclass(BlockedHostError, HttpFetchError)


def test_pagina_de_produto_nao_tenta_o_browser_depois_de_um_bloqueio_ssrf():
    calls = []

    def http_blocked(url, country):
        raise BlockedHostError("interno")

    def browser_spy(url):
        calls.append(url)
        return "<html/>"

    with pytest.raises(BlockedHostError):
        product_page.fetch_product_page("https://loja.pt/p", http=http_blocked, browser=browser_spy)
    assert calls == []                                                 # o browser NÃO foi chamado

    def http_fails(url, country):
        raise HttpFetchError("HTTP 403", 403)

    assert product_page.fetch_product_page("https://loja.pt/p", http=http_fails, browser=lambda u: "<html>ok</html>") == "<html>ok</html>"


def test_scraper_nao_cai_no_browser_com_destino_interno(monkeypatch):
    class S(base_scraper.BaseScraper):
        store = "teste"

        def parse(self, html):
            return []

    def blocked(*a, **k):
        raise BlockedHostError("interno")

    monkeypatch.setattr(base_scraper, "HTTP_FIRST", True)
    monkeypatch.setattr(base_scraper.fetch_mode, "should_try_http", lambda s: True)
    monkeypatch.setattr(base_scraper, "fetch_http", blocked)
    with pytest.raises(BlockedHostError):
        S()._try_http("https://loja.pt/?q=x")


# ---------- browser ----------
class FakeRoute:
    def __init__(self, url, rtype="document"):
        self.request = type("R", (), {"url": url, "resource_type": rtype})()
        self.log = []

    def abort(self, reason=None):
        self.log.append(("abort", reason))

    def continue_(self):
        self.log.append(("continue",))


def test_browser_recusa_pedidos_para_a_rede_interna(monkeypatch):
    monkeypatch.setattr(browser, "host_is_public", lambda h: h == "loja.pt")
    ok = FakeRoute("https://loja.pt/p")
    bad = FakeRoute("http://169.254.169.254/latest/meta-data/")
    img = FakeRoute("https://loja.pt/a.png", "image")
    for r in (ok, bad, img):
        browser._route(r)
    assert ok.log == [("continue",)] and bad.log == [("abort", "blockedbyclient")] and img.log[0][0] == "abort"
    data = FakeRoute("data:text/plain,x")
    browser._route(data)                                              # esquemas que não são http(s) não saem da máquina
    assert data.log == [("continue",)]


# ---------- redirecionamentos: nunca se pede um salto antes de o validar ----------
def _patch_client(monkeypatch, handler):
    real = httpx.Client
    monkeypatch.setattr(site_security.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    site_security._host_cache.clear()
    monkeypatch.setattr(site_security, "_resolve", lambda h: ["8.8.8.8"])


def test_redirecionamento_para_endereco_interno_nao_chega_a_ser_pedido(monkeypatch):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data/"})

    _patch_client(monkeypatch, handler)
    chain = site_security._redirect_chain("https://loja.pt/p")
    assert chain == ["https://loja.pt/p", "https://169.254.169.254/latest/meta-data/"]
    assert requested == ["https://loja.pt/p"]                         # o salto interno NÃO foi pedido


def test_redirecionamento_para_http_nao_e_seguido(monkeypatch):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(301, headers={"location": "http://loja.pt/inseguro"})

    _patch_client(monkeypatch, handler)
    assert site_security._redirect_chain("https://loja.pt/p")[-1] == "http://loja.pt/inseguro" and len(requested) == 1


# ---------- cookie_secret ----------
def _settings(tmp_path, toml, **kw):
    from backend.config import Settings
    f = tmp_path / "secrets.toml"
    if toml is None:
        f.unlink(missing_ok=True)
    else:
        f.write_text(toml, encoding="utf-8")
    return Settings(_env_file=None, environment="production", auth_required=True, secrets_file=str(f), **kw)


GOOD = ('[auth]\nredirect_uri = "https://x.pt/app/oauth2callback"\ncookie_secret = "' + "k" * 48 + '"\n'
        'client_id = "abc"\nclient_secret = "def"\n')


def test_secrets_do_exemplo_ou_fracos_impedem_o_arranque(tmp_path):
    assert _settings(tmp_path, GOOD).auth_secret_problems() == []
    with open(".streamlit/secrets.toml.example", encoding="utf-8") as fh:
        example = fh.read()
    assert len(_settings(tmp_path, example).auth_secret_problems()) >= 2                       # cookie_secret e credenciais de exemplo
    assert any("cookie_secret" in p for p in _settings(tmp_path, GOOD.replace("k" * 48, "curto")).auth_secret_problems())
    assert any("https" in p for p in _settings(tmp_path, GOOD.replace("https://", "http://")).auth_secret_problems())
    assert any("em falta" in p for p in _settings(tmp_path, None).auth_secret_problems())
    assert any("em falta" in p for p in _settings(tmp_path, "isto não é toml [[[").auth_secret_problems())


def test_secrets_so_se_exigem_em_producao_com_login(tmp_path):
    from backend.config import Settings
    assert Settings(_env_file=None, secrets_file=str(tmp_path / "nao-existe.toml")).auth_secret_problems() == []          # local
    assert Settings(_env_file=None, environment="production", auth_required=False,
                    secrets_file=str(tmp_path / "x")).auth_secret_problems() == []


# ---------- PATCH /profile ----------
def test_patch_profile_nao_altera_outras_contas():
    from fastapi.testclient import TestClient
    from backend.db.database import SessionLocal
    from backend.db.init_db import ensure_schema
    from backend.main import create_app
    from backend.services.profile import get_profile
    ensure_schema()
    c = TestClient(create_app())
    r = c.patch("/profile", json={"owner": "vitima@x.pt", "prefs": {"email_alerts": True}})
    assert r.status_code == 422 and "owner" in r.text
    assert c.patch("/profile", json={"db": 1}).status_code == 422
    with SessionLocal() as db:
        assert get_profile(db, "vitima@x.pt").prefs.email_alerts is False
    assert c.patch("/profile", json={"country": "ES"}).status_code == 200
    assert c.patch("/profile", json={"country": "PT"}).status_code == 200


# ---------- Chromium real: o filtro de SSRF funciona de verdade ----------
def test_chromium_real_recusa_a_rede_interna():
    """Sem autorização explícita, o browser não abre um servidor em 127.0.0.1 (nem segue um redirecionamento para lá)."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><body>segredo interno</body></html>")

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        try:
            html = browser.fetch_html(f"http://127.0.0.1:{srv.server_address[1]}/", timeout_ms=8000)
        except Exception as e:                              # noqa: BLE001 - recusa = exceção do Playwright (ERR_BLOCKED_BY_CLIENT)
            assert "BLOCKED" in str(e).upper() or "blocked" in str(e).lower() or "interno" in str(e)
        else:
            assert "segredo interno" not in html
        assert hits == []                                    # o servidor interno nunca foi contactado
    finally:
        srv.shutdown()
