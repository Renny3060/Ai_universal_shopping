"""Via rápida: pedido HTTP simples (sem browser). 0,3 a 1,5 s por página contra 2 a 5 s do browser.

Só serve em lojas que entregam a lista de produtos no HTML inicial e não bloqueiam clientes sem browser
(medido: ~30% das lojas). Quando falha, o scraper usa o browser. Nunca contorna captchas nem desafios:
se a loja pede prova de que somos humanos, desistimos desta via."""
import ipaddress
import random
import time
from typing import Optional

import httpx

from backend.agents.group2_search.anti_block import browser_headers
from backend.agents.group2_search.block_detector import detect_block
from backend.services.site_security import host_is_public

MIN_BYTES = 1500          # abaixo disto é uma página de erro/bloqueio, não uma listagem
DEFAULT_TIMEOUT = 8.0
MAX_BYTES = 5_000_000      # uma página de loja não passa disto: acima é erro ou ataque (esgotaria a memória)


class BlockedAddress(httpx.RequestError):
    """O pedido ia para um endereço interno/privado (SSRF)."""


class HttpFetchError(Exception):
    """O pedido simples não serve (bloqueio, erro, página vazia). O chamador passa ao browser."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class BlockedHostError(HttpFetchError):
    """Destino interno/privado: o chamador tem de desistir, nunca passar ao browser."""


_client: Optional[httpx.Client] = None


def _guard_public_host(request: httpx.Request) -> None:
    """Corre em CADA pedido, incluindo redirecionamentos: recusa endereços internos/privados (SSRF).
    Sem isto, um site podia redirecionar o servidor para http://127.0.0.1/... ou para a rede local."""
    if not host_is_public(request.url.host):
        raise BlockedAddress(f"endereço interno bloqueado: {request.url.host}")


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            follow_redirects=True,
            timeout=httpx.Timeout(DEFAULT_TIMEOUT, connect=5.0),
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
            event_hooks={"request": [_guard_public_host]},
        )
    return _client


def fetch_http(url: str, country: str = "PT", timeout: float = DEFAULT_TIMEOUT,
               headers: Optional[dict] = None) -> str:
    """HTML (ou JSON de uma API) por HTTP simples. Levanta HttpFetchError se não for utilizável.
    headers: cabeçalhos a juntar/substituir (ex.: Accept: application/json para APIs de plataformas)."""
    try:
        with _get_client().stream("GET", url, headers={**browser_headers(country), **(headers or {})}, timeout=timeout) as resp:
            status = resp.status_code
            if status >= 400:
                raise HttpFetchError(f"HTTP {status}", status)
            ctype = resp.headers.get("content-type", "")
            if ctype and "html" not in ctype and "xml" not in ctype and "json" not in ctype:
                raise HttpFetchError(f"tipo inesperado: {ctype}", status)
            declared = resp.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_BYTES:
                raise HttpFetchError(f"resposta demasiado grande ({declared} bytes)", status)
            buf = bytearray()
            deadline = time.monotonic() + max(timeout, 1.0) * 3      # o timeout do httpx é POR leitura: um servidor que
            for chunk in resp.iter_bytes():                          # pinga bytes devagar prendia a thread para sempre
                buf += chunk
                if len(buf) > MAX_BYTES:
                    raise HttpFetchError(f"resposta demasiado grande (> {MAX_BYTES} bytes)", status)
                if time.monotonic() > deadline:
                    raise HttpFetchError("resposta demasiado lenta (prazo total excedido)", status)
            try:
                html = bytes(buf).decode(resp.encoding or "utf-8", errors="replace")
            except LookupError:                                      # charset inventado no cabeçalho
                html = bytes(buf).decode("utf-8", errors="replace")
    except BlockedAddress as e:
        raise BlockedHostError(str(e)) from e                 # NÃO é "o pedido simples não serviu": o chamador não pode tentar o browser
    except httpx.HTTPError as e:
        raise HttpFetchError(f"{type(e).__name__}: {e}") from e
    if len(html) < MIN_BYTES and "json" not in ctype:        # respostas JSON de APIs podem ser curtas
        raise HttpFetchError(f"página demasiado pequena ({len(html)} bytes)", status)
    reason = detect_block(html)
    if reason:
        raise HttpFetchError(f"bloqueio: {reason}", status)
    return html


def jitter(lo: float = 0.05, hi: float = 0.25) -> float:
    return random.uniform(lo, hi)
