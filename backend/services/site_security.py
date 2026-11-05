"""Verificação de segurança ANTES de abrir uma loja e ANTES de encomendar (Agente 14, parte ativa).

Camadas, da mais barata para a mais cara. Um problema 'block' impede a abertura; 'warn' avisa.
1. Regras sobre o endereço (url_safety): HTTPS, sem IP, sem '@', domínio pertence à loja.
2. Lista de encurtadores e domínios bloqueados (data/blocked_domains.txt, um por linha).
3. DNS: o domínio tem de resolver só para IPs públicos (evita que a API seja usada para aceder
   à rede interna: SSRF).
4. Certificado TLS válido e não expirado.
5. Redirecionamentos: o destino final tem de continuar no domínio da loja e em HTTPS.

Nada disto prova que a loja é honesta: só apanha os problemas técnicos óbvios.
As funções de rede estão separadas (_resolve, _tls_expiry_days, _redirect_chain) para se testar sem rede."""
import ipaddress
import socket
import ssl
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urljoin, urlsplit

import httpx

from backend.config import DATA_DIR
from backend.services.url_safety import check_url

OK, WARN, BLOCK = "ok", "warn", "block"
MAX_REDIRECTS = 5
NET_TIMEOUT = 6.0
TLS_WARN_DAYS = 14

SHORTENERS = frozenset({
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly",
    "cutt.ly", "shorturl.at", "rb.gy", "tiny.cc", "s.id",
})
SUSPICIOUS_TLDS = frozenset({"zip", "mov", "click", "country", "gq", "tk", "ml", "cf", "ga"})


@dataclass
class SiteCheck:
    level: str = OK
    problems: list[str] = field(default_factory=list)       # motivos de bloqueio
    warnings: list[str] = field(default_factory=list)
    checks_done: list[str] = field(default_factory=list)
    final_url: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.level != BLOCK

    def _block(self, msg: str) -> None:
        self.problems.append(msg)
        self.level = BLOCK

    def _warn(self, msg: str) -> None:
        self.warnings.append(msg)
        if self.level == OK:
            self.level = WARN


def _strip_www(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


def _blocked_domains() -> set[str]:
    path = DATA_DIR / "blocked_domains.txt"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {ln.strip().lower() for ln in lines if ln.strip() and not ln.startswith("#")}


def _host_matches(host: str, domains: set[str]) -> bool:
    h = _strip_www(host.lower())
    return any(h == d or h.endswith("." + d) for d in domains)


def is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        # Formas IPv6 que trazem um IPv4 dentro (mapeado, 6to4, Teredo, NAT64 64:ff9b::/96): o que conta é o IPv4 embutido,
        # senão 64:ff9b::7f00:1 (= 127.0.0.1) passava por "global".
        embedded = [addr.ipv4_mapped, addr.sixtofour]
        if addr.teredo:
            embedded += [addr.teredo[1]]
        if addr in ipaddress.ip_network("64:ff9b::/96"):
            embedded.append(ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF))
        if any(v4 is not None and not is_public_ip(str(v4)) for v4 in embedded):
            return False
    return addr.is_global and not addr.is_multicast


_HOST_TTL_S = 60.0
_host_cache: dict[str, tuple[float, bool]] = {}


def host_is_public(host: str) -> bool:
    """True só se o nome (ou IP) resolve APENAS para endereços públicos. Usado pelo httpx, pelo browser e pelas verificações de
    redirecionamento: é a defesa contra SSRF. Resultado em cache 60 s (um browser pede dezenas de recursos por página)."""
    host = (host or "").strip().strip("[]").lower()
    if not host:
        return False
    now = time.monotonic()
    hit = _host_cache.get(host)
    if hit and now - hit[0] < _HOST_TTL_S:
        return hit[1]
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        try:
            ips = _resolve(host)
        except OSError:
            ips = []
    ok = bool(ips) and all(is_public_ip(ip) for ip in ips)
    if len(_host_cache) > 4096:
        _host_cache.clear()
    _host_cache[host] = (now, ok)
    return ok


# ---------- rede (substituídas nos testes) ----------
def _resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    return sorted({i[4][0] for i in infos})


def _tls_expiry_days(host: str) -> int:
    """Dias até o certificado expirar. Levanta ssl.SSLError se o certificado for inválido."""
    ctx = ssl.create_default_context()
    with socket.create_connection((host, 443), timeout=NET_TIMEOUT) as raw:
        with ctx.wrap_socket(raw, server_hostname=host) as tls:
            cert = tls.getpeercert()
    expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), tz=timezone.utc)
    return (expires - datetime.now(timezone.utc)).days


def _redirect_chain(url: str) -> list[str]:
    """Segue os redirecionamentos à mão (sem sair do domínio original sem avisar). Devolve os URLs visitados."""
    chain = [url]
    with httpx.Client(follow_redirects=False, timeout=NET_TIMEOUT,
                      headers={"User-Agent": "Mozilla/5.0 (compatible; shopping-check)"}) as client:
        for hop_no in range(MAX_REDIRECTS):
            if hop_no:                                  # o 1.º URL já foi validado; cada salto novo valida-se ANTES de ser pedido
                parts = urlsplit(chain[-1])
                if parts.scheme != "https" or not host_is_public(parts.hostname or ""):
                    return chain                        # o ciclo de validação abaixo recusa este salto; nunca chega a ser pedido
            resp = client.get(chain[-1])
            loc = resp.headers.get("location")
            if resp.status_code not in (301, 302, 303, 307, 308) or not loc:
                return chain
            chain.append(urljoin(chain[-1], loc))
    return chain


def check_site(url: str, store_cfg: Optional[dict] = None, live: bool = True) -> SiteCheck:
    """Verifica um endereço. store_cfg = entrada de stores.py (para saber a que domínio pertence).
    live=False só faz as regras locais (sem DNS/TLS/redirecionamentos)."""
    result = SiteCheck(final_url=url)
    cfg = store_cfg or {}

    static = check_url(url, cfg.get("base_url") if not cfg.get("any_domain") else None, cfg.get("extra_domains"))
    result.checks_done.append("regras do endereço")
    for p in static.problems:
        result._block(p)
    if not store_cfg:
        result._warn("Loja desconhecida: não é possível confirmar que o domínio lhe pertence.")

    try:
        host = (urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return result            # check_url já bloqueou o URL malformado
    if not host:
        return result

    result.checks_done.append("listas de domínios")
    if _host_matches(host, set(SHORTENERS)):
        result._block("Encurtador de links: o destino real é escondido.")
    if _host_matches(host, _blocked_domains()):
        result._block("Domínio na lista de bloqueados.")
    if host.rsplit(".", 1)[-1] in SUSPICIOUS_TLDS:
        result._warn(f"Terminação de domínio frequente em fraudes (.{host.rsplit('.', 1)[-1]}).")

    if not live or not result.ok:
        return result

    result.checks_done.append("DNS")
    try:
        ips = _resolve(host)
    except OSError:
        result._block("O domínio não resolve (não existe ou está em baixo).")
        return result
    if not ips or not all(is_public_ip(ip) for ip in ips):
        result._block("O domínio aponta para um endereço interno/privado.")
        return result

    result.checks_done.append("certificado TLS")
    try:
        days = _tls_expiry_days(host)
        if days < 0:
            result._block("Certificado TLS expirado.")
        elif days < TLS_WARN_DAYS:
            result._warn(f"Certificado TLS expira em {days} dias.")
    except (ssl.SSLError, OSError):
        result._block("Certificado TLS inválido ou ligação segura falhou.")
        return result

    result.checks_done.append("redirecionamentos")
    try:
        chain = _redirect_chain(url)
    except (httpx.HTTPError, OSError):
        result._warn("Não foi possível confirmar os redirecionamentos (loja lenta ou a bloquear pedidos automáticos).")
        return result
    result.final_url = chain[-1]
    allowed = ({_strip_www((urlsplit(cfg["base_url"]).hostname or "").lower())}
               if cfg.get("base_url") and not cfg.get("any_domain") else {_strip_www(host)})
    allowed |= {_strip_www(d.lower()) for d in cfg.get("extra_domains", [])}
    for hop in chain[1:]:
        parts = urlsplit(hop)
        if parts.scheme != "https":
            result._block("Redireciona para uma ligação sem HTTPS.")
            break
        hop_host = (parts.hostname or "").lower()
        if not host_is_public(hop_host):
            result._block("Redireciona para um endereço interno/privado.")
            break
        if not _host_matches(hop_host, allowed):
            result._block(f"Redireciona para outro domínio ({hop_host}).")
            break
        if _host_matches(hop_host, set(SHORTENERS) | _blocked_domains()):
            result._block("Redireciona para um domínio bloqueado.")
            break
    if len(chain) > MAX_REDIRECTS:
        result._warn("Muitos redirecionamentos.")
    return result


def pre_order_checklist(item, store_cfg: Optional[dict] = None, live: bool = True) -> SiteCheck:
    """Verificação final antes de encomendar: o site (check_site) + o que sabemos do artigo.
    item: RankedProduct. Os avisos do artigo nunca bloqueiam, mas têm de ser vistos."""
    result = check_site(item.product.url, store_cfg, live=live)
    result.checks_done.append("dados do artigo")
    if item.shipping is None:
        result._warn("Portes desconhecidos: o total final pode ser maior.")
    if item.taxes:
        result._warn(f"Inclui {item.taxes:.2f} € de impostos estimados; podem variar na alfândega.")
    if item.warranty_months is None:
        result._warn("Garantia desconhecida: confirma na loja antes de pagar.")
    elif item.warranty_months == 0:
        result._warn("Sem garantia legal de consumo (anúncio de particular).")
    if item.vendor_risk == "high":
        result._warn("Vendedor de risco alto: " + (item.vendor_note or ""))
    elif item.vendor_risk == "medium":
        result._warn("Vendedor de risco médio: " + (item.vendor_note or ""))
    if not item.product.in_stock:
        result._warn("Artigo indicado como indisponível.")
    return result
