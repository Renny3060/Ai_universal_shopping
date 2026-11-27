"""Browser real (Chromium/Playwright) partilhado.

Antes, cada página lançava um Chromium novo (~1 s), esperava 1 a 3 s "por cortesia" e fazia 4 scrolls
de 600 ms fixos (cerca de 8 s por página, mesmo com a página já pronta). Agora:
- um pequeno conjunto de threads fixas, cada uma com o seu browser, reutilizado entre páginas e pesquisas;
- imagens, vídeo e tipos de letra não são descarregados (só lemos o HTML);
- a espera termina quando a página está pronta (scroll adaptativo, sem tempos fixos);
- cortesia só quando o mesmo domínio é pedido outra vez em poucos segundos.

O Playwright síncrono não é thread-safe: cada thread do conjunto tem o seu próprio Playwright."""
import atexit
import os
import random
import threading
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Optional
from urllib.parse import urlsplit

from loguru import logger
from playwright.sync_api import sync_playwright

from backend.agents.group2_search.anti_block import random_user_agent
from backend.config import DATA_DIR
from backend.services.site_security import host_is_public

DEBUG_DIR = DATA_DIR / "debug"
DEBUG_DIR.mkdir(exist_ok=True)

MAX_BROWSERS = 6                      # browsers em simultâneo (cada um usa ~150 MB)
HOST_GAP_S = (0.6, 1.4)               # pausa mínima entre dois pedidos ao MESMO domínio
BLOCKED_RESOURCES = frozenset({"image", "media", "font"})
MAX_SCROLLS = 4

# Espera até existir pelo menos um elemento com um número diferente de zero.
# Assim ignora cartões vazios (skeleton) e preços "0,00 €".
_WAIT_FOR_VALUE = """
sel => [...document.querySelectorAll(sel)].some(e => /[1-9]/.test(e.textContent))
"""

_tls = threading.local()
_pool: Optional[ThreadPoolExecutor] = None
_pool_lock = threading.Lock()
_last_hit: dict[str, float] = {}
_hit_lock = threading.Lock()
STATS = {"launches": 0, "fetches": 0}          # para diagnóstico e testes


def _get_pool() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=MAX_BROWSERS, thread_name_prefix="browser")
        return _pool


def _launch_args() -> list[str]:
    """Dentro de um contentor Docker sem privilégios o sandbox do Chromium não arranca. CHROMIUM_NO_SANDBOX=1 (definido no
    Dockerfile) desliga-o: aceitável SÓ porque o contentor é o isolamento (utilizador sem privilégios, sem capacidades, sem
    montagens do anfitrião). Fora de contentores deixa-se o sandbox ligado."""
    return ["--no-sandbox", "--disable-dev-shm-usage"] if os.environ.get("CHROMIUM_NO_SANDBOX") == "1" else []


def _browser(headless: bool = True):
    """Browser desta thread; lança-o só se ainda não existir ou se tiver morrido."""
    b = getattr(_tls, "browser", None)
    if b is not None:
        try:
            if b.is_connected():
                return b
        except Exception:
            pass
        _drop_browser()
    pw = getattr(_tls, "pw", None)
    if pw is None:
        pw = sync_playwright().start()
        _tls.pw = pw
    b = pw.chromium.launch(headless=headless, args=_launch_args())
    STATS["launches"] += 1
    _tls.browser = b
    return b


def _drop_browser() -> None:
    """Esquece (e fecha, se possível) o browser e o Playwright desta thread."""
    for name in ("browser", "pw"):
        obj = getattr(_tls, name, None)
        if obj is not None:
            try:
                obj.close() if name == "browser" else obj.stop()
            except Exception:
                pass
            setattr(_tls, name, None)


def _polite_gap(url: str) -> None:
    """Pausa curta só se o mesmo domínio foi pedido há pouco (a loja inteira não espera por si)."""
    host = urlsplit(url).netloc
    wait = 0.0
    with _hit_lock:
        now = time.monotonic()
        last = _last_hit.get(host)
        if last is not None:
            gap = random.uniform(*HOST_GAP_S)
            wait = max(0.0, last + gap - now)
        _last_hit[host] = now + wait
        if len(_last_hit) > 2000:                         # não cresce sem limite com milhares de domínios
            for h in [h for h, t in _last_hit.items() if t < now - 60]:
                del _last_hit[h]
    if wait:
        time.sleep(wait)


def _route(route) -> None:
    """Recusa recursos pesados e QUALQUER pedido para um endereço interno/privado (SSRF). O Chromium corre dentro do mesmo
    contentor que os dados: uma página (ou um redirecionamento) não pode fazê-lo falar com a rede interna."""
    req = route.request
    if req.resource_type in BLOCKED_RESOURCES:
        route.abort()
        return
    parts = urlsplit(req.url)
    if parts.scheme in ("http", "https") and not host_is_public(parts.hostname or ""):
        route.abort("blockedbyclient")
        return
    route.continue_()


class BlockedPage(Exception):
    """A página (ou um redirecionamento dela) aponta para um endereço interno/privado."""


def _scroll_until_stable(page) -> None:
    """Desce até a altura da página deixar de crescer (carregamento preguiçoso), no máximo MAX_SCROLLS."""
    last = page.evaluate("document.body ? document.body.scrollHeight : 0")
    for _ in range(MAX_SCROLLS):
        page.mouse.wheel(0, 1400)
        page.wait_for_timeout(250)
        height = page.evaluate("document.body ? document.body.scrollHeight : 0")
        if height == last:
            break
        last = height


def _fetch_once(url: str, wait_selector: Optional[str], timeout_ms: int, headless: bool) -> str:
    ctx = _browser(headless).new_context(
        user_agent=random_user_agent(),
        locale="pt-PT",
        timezone_id="Europe/Lisbon",
        viewport={"width": 1366, "height": 850},
        service_workers="block",                      # um service worker contornaria o filtro de pedidos
    )
    try:
        ctx.route("**/*", _route)
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        final_host = urlsplit(page.url).hostname or ""
        if page.url.startswith(("http://", "https://")) and not host_is_public(final_host):
            raise BlockedPage(f"endereço interno bloqueado: {final_host}")
        if wait_selector:
            try:
                page.wait_for_function(_WAIT_FOR_VALUE, arg=wait_selector, timeout=15000)
            except Exception:
                pass
        else:
            page.wait_for_timeout(1200)
        _scroll_until_stable(page)
        return page.content()
    finally:
        ctx.close()


def _fetch_in_worker(url: str, wait_selector: Optional[str], timeout_ms: int, headless: bool) -> str:
    STATS["fetches"] += 1
    try:
        return _fetch_once(url, wait_selector, timeout_ms, headless)
    except Exception as e:
        # Browser morto (fechado pelo sistema, crash): recomeça uma vez com um browser novo.
        if "closed" in str(e).lower() or "crash" in str(e).lower() or "disconnected" in str(e).lower():
            logger.warning(f"Browser perdido ({type(e).__name__}); a relançar.")
            _drop_browser()
            return _fetch_once(url, wait_selector, timeout_ms, headless)
        raise


def fetch_html(url: str, wait_selector: Optional[str] = None,
               save_as: Optional[str] = None, timeout_ms: int = 30000,
               headless: bool = True) -> str:
    """Devolve o HTML já renderizado da página, usando um browser partilhado do conjunto."""
    if urlsplit(url).scheme.lower() not in ("http", "https"):      # nunca file://, javascript:, chrome://...
        raise BlockedPage(f"esquema não permitido: {urlsplit(url).scheme or url[:20]!r}")
    _polite_gap(url)
    if headless:
        future = _get_pool().submit(_fetch_in_worker, url, wait_selector, timeout_ms, True)
        try:
            html = future.result(timeout=timeout_ms / 1000 + 60)
        except FuturesTimeout:
            future.cancel()                     # se ainda estava na fila, não chega a ocupar um browser
            raise
    else:                                       # modo visível (diagnóstico): browser próprio, descartável
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            try:
                ctx = browser.new_context(user_agent=random_user_agent(), locale="pt-PT")
                page = ctx.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(2500)
                html = page.content()
            finally:
                browser.close()

    if save_as:
        (DEBUG_DIR / Path(save_as).name).write_text(html, encoding="utf-8")      # só o nome: sem ../ vindo do nome da loja
    return html


@atexit.register
def _shutdown() -> None:
    global _pool
    if _pool is not None:
        _pool.shutdown(wait=False, cancel_futures=True)
