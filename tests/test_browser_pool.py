"""Testes com Chromium real contra um servidor local (sem internet). Saltam se o Chromium não estiver instalado."""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.agents.group2_search import browser

PAGE = b"""<html><body><h1>Loja</h1>
<div class="card"><h3>SSD 1TB</h3><span class="p">59,90 \xe2\x82\xac</span><img src="/img/a.png"></div>
<script>document.body.insertAdjacentHTML('beforeend','<p id="js">renderizado por js</p>')</script>
</body></html>"""

hits: list[str] = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        hits.append(self.path)
        if self.path.startswith("/img/"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(b"\x89PNG")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


@pytest.fixture(autouse=True)
def _allow_loopback(monkeypatch):
    """O browser recusa a rede interna (SSRF); estes testes usam um servidor local de propósito."""
    monkeypatch.setattr(browser, "host_is_public", lambda host: host in ("127.0.0.1", "localhost"))


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module", autouse=True)
def chromium_disponivel():
    try:
        browser.fetch_html("about:blank", timeout_ms=15000)
    except Exception as e:                      # noqa: BLE001
        pytest.skip(f"Chromium indisponível: {e}")


def test_devolve_html_renderizado_por_javascript(server):
    html = browser.fetch_html(server + "/")
    assert "renderizado por js" in html and "59,90" in html


def test_browser_e_reutilizado_entre_paginas(server):
    browser.fetch_html(server + "/?a=1")
    launches = browser.STATS["launches"]
    for i in range(4):
        browser.fetch_html(server + f"/?b={i}")
    assert browser.STATS["launches"] == launches          # nenhum Chromium novo
    assert browser.STATS["launches"] <= browser.MAX_BROWSERS


def test_imagens_nao_sao_descarregadas(server):
    hits.clear()
    browser.fetch_html(server + "/?img=1")
    assert not [h for h in hits if h.startswith("/img/")]


def test_paginas_seguintes_sao_rapidas(server):
    browser.fetch_html(server + "/?warm=1")
    t = time.monotonic()
    for i in range(3):
        browser.fetch_html(server + f"/?fast={i}", wait_selector=".p")
    per_page = (time.monotonic() - t) / 3
    assert per_page < 2.5, f"{per_page:.2f}s por página (antes: ~8 s)"


def test_paralelo_usa_browsers_do_conjunto(server):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(6) as ex:
        out = list(ex.map(lambda i: browser.fetch_html(server + f"/?p={i}"), range(12)))
    assert all("59,90" in h for h in out)
    assert browser.STATS["launches"] <= browser.MAX_BROWSERS


def test_cortesia_so_para_o_mesmo_dominio():
    t = time.monotonic()
    browser._polite_gap("https://a-primeiro.example/x")
    browser._polite_gap("https://b-outro.example/x")
    assert time.monotonic() - t < 0.2                    # domínios diferentes: sem espera
    t = time.monotonic()
    browser._polite_gap("https://a-primeiro.example/y")
    assert 0.0 <= time.monotonic() - t < 2.0               # mesmo domínio: espera curta
