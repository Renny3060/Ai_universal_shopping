"""Sondador de lojas: de um domínio a uma loja pronta a pesquisar, sem configuração manual.

Estados (de `ProbeResult.state`):
  ativa            -> pesquisa descoberta e validada; `cfg` pronto para o registo de lojas
  bloqueada        -> o site recusa clientes automáticos (HTTP e browser); fica com ligação direta na interface
  sem_pesquisa     -> abre, mas não se encontrou uma pesquisa que devolva produtos legíveis
  inacessivel      -> o domínio não abre
  moeda_desconhecida -> loja numa moeda sem taxa de câmbio (preços seriam errados), não é ativada

Validação importante: os produtos têm de ser da PESQUISA (título com uma palavra do termo). Evita aceitar
páginas que ignoram o termo e mostram sempre os mesmos destaques."""
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urlsplit

from backend.agents.group2_search.auto_selectors import EURO_COUNTRIES, vertical_for
from backend.agents.group2_search.batch_discovery import category_key, term_for
from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search import platform_apis
from backend.agents.group2_search.http_fetch import HttpFetchError, fetch_http
from backend.agents.group2_search.search_discovery import discover_template
from backend.services.currency import COUNTRY_CURRENCY, currency_for_country
from backend.services.regions import in_eu

ACTIVE, BLOCKED, NO_SEARCH, UNREACHABLE, UNKNOWN_CURRENCY = (
    "ativa", "bloqueada", "sem_pesquisa", "inacessivel", "moeda_desconhecida")
MIN_RELEVANT = 3
DISCOVERY_TIMEOUT = 5.0     # pedidos de descoberta: lojas lentas não valem o tempo
BROWSER_PROBES = 2        # padrões comuns testados com browser (cada carregamento custa ~3 s)
MAX_PROBES = 6            # padrões comuns testados por loja (os mais usados estão primeiro)


@dataclass
class ProbeResult:
    name: str
    base_url: str
    state: str
    mode: Optional[str] = None            # 'http' | 'browser'
    template: Optional[str] = None
    how: str = ""
    n_products: int = 0
    detail: str = ""
    cfg: dict = field(default_factory=dict)


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def term_words(term: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", _fold(term)) if len(w) >= 3]


def mentions_term(html: str, term: str) -> bool:
    """Todas as palavras do termo aparecem no HTML (com ou sem acentos). Barato (sem parse): serve para
    saltar páginas que não podem ser uma listagem da pesquisa (404, página inicial)."""
    low = html.lower()
    raw = [w for w in re.findall(r"\w+", term.lower()) if len(w) >= 3]
    return all(w in low or _fold(w) in low for w in raw) if raw else True


def relevant_count(items, term: str) -> int:
    """Quantos produtos têm no título pelo menos uma palavra do termo pesquisado."""
    words = term_words(term)
    if not words:
        return len(items)
    return sum(1 for i in items if any(w in _fold(i.title) for w in words))


def currency_ok(country: str, currency: Optional[str] = None) -> Optional[str]:
    """Moeda a usar na loja, ou None se não houver taxa (preços seriam errados)."""
    c = (country or "").upper()
    if currency:
        return currency.upper()
    if c in EURO_COUNTRIES:
        return "EUR"
    return COUNTRY_CURRENCY.get(c)


def build_cfg(name: str, base_url: str, template: str, country: str, category: str,
              mode: str, currency: str, api: Optional[str] = None) -> dict:
    country = country.upper()
    cfg = {
        "search_url": template,
        "base_url": f"{urlsplit(base_url).scheme}://{urlsplit(base_url).netloc}",
        "country": country,
        "currency": currency,
        "verticals": vertical_for(category_key(category)),
        "fetch": "browser" if mode == "browser" else None,
        "api": api,
        "region": "NON_EU" if not in_eu(country) else ("PT" if country == "PT" else "EU"),
        "probed_at": time.strftime("%Y-%m-%d"),
    }
    return {k: v for k, v in cfg.items() if v is not None}


def _probe_with(fetch: Callable[[str], str], name: str, base_url: str, term: str, country: str,
                currency: str, max_probes: int = MAX_PROBES) -> tuple[Optional[str], str, int, str]:
    """Descoberta com uma via de leitura. Devolve (modelo, como, nº relevantes, motivo da falha)."""
    scraper = ConfigurableScraper(f"probe_{name}", {"base_url": base_url, "country": country, "currency": currency})

    def count(html: str) -> int:
        if not mentions_term(html, term):         # uma pesquisa de verdade menciona o termo: poupa a análise (CPU)
            return 0
        return relevant_count(scraper.parse(html), term)

    tpl, how, n = discover_template(base_url, term, fetch, count, min_products=MIN_RELEVANT, max_probes=max_probes)
    return (tpl, how, n, "") if tpl else (None, "", 0, how)


def _relevant_dicts(items: list[dict], term: str) -> int:
    words = term_words(term)
    if not words:
        return len(items)
    return sum(1 for i in items if any(w in _fold(i["title"]) for w in words))


def _try_api(http, name: str, base_url: str, term: str, country: str, category: str, currency: str,
             result: "ProbeResult") -> bool:
    """Tenta os conectores de plataforma (Shopify, WooCommerce...). True se ativou a loja."""
    def fetch(url: str, headers: dict) -> str:
        return http(url, country, DISCOVERY_TIMEOUT, headers=headers)

    platform, items = platform_apis.discover_api(base_url, term, fetch, lambda its: _relevant_dicts(its, term),
                                                 min_products=MIN_RELEVANT)
    if not platform:
        return False
    tpl = platform_apis.html_search_template(platform, base_url)
    result.state, result.mode, result.template = ACTIVE, "http", tpl
    result.how, result.n_products = f"API {platform}", _relevant_dicts(items, term)
    result.cfg = build_cfg(name, base_url, tpl, country, category, "http", currency, api=platform)
    result.cfg["fetch"] = "http"
    return True


def toggle_www(url: str) -> str:
    """Mesmo endereço com/sem 'www.' (domínios que só existem numa das formas)."""
    parts = urlsplit(url)
    host = parts.netloc
    alt = host[4:] if host.startswith("www.") else f"www.{host}"
    return parts._replace(netloc=alt).geturl()


def _failure_state(home_ok: bool, home_err: Optional[Exception]) -> str:
    """Estado quando a página inicial não abriu: bloqueada (o servidor recusou) ou inacessível (nem respondeu)."""
    if home_ok:
        return NO_SEARCH
    status = getattr(home_err, "status", None)
    if status in (401, 403, 429, 503) or "bloqueio" in str(home_err):
        return BLOCKED
    return UNREACHABLE if status is None else NO_SEARCH      # com um código HTTP (ex.: 404) o servidor respondeu


def _respecting_robots(http: Callable[..., str]) -> Callable[..., str]:
    """Envolve a função de leitura para recusar páginas proibidas pelo robots.txt (RESPECT_ROBOTS)."""
    from backend.services import robots

    def guarded(url: str, *args, **kwargs) -> str:
        robots.guard(url)
        return http(url, *args, **kwargs)
    return guarded


def probe_site(
    name: str,
    base_url: str,
    country: str,
    category: str = "Eletrónica",
    term: Optional[str] = None,
    browser_fetch: Optional[Callable[[str], str]] = None,
    http: Callable[..., str] = fetch_http,
    use_api: bool = True,
    apis_only: bool = False,
) -> ProbeResult:
    """Sonda uma loja. browser_fetch (opcional) = função url->html com browser, usada se o HTTP for recusado."""
    country = country.upper()
    term = term or term_for(category, country)
    currency = currency_ok(country)
    http = _respecting_robots(http)
    base_url = base_url if "://" in base_url else f"https://{base_url}"
    result = ProbeResult(name=name, base_url=base_url, state=NO_SEARCH)
    if currency is None:
        result.state, result.detail = UNKNOWN_CURRENCY, f"sem taxa de câmbio para o país {country}"
        return result

    # 1. Página inicial por HTTP. Se a ligação falha (DNS/ligação, não um 403), tenta a variante com/sem "www.".
    home_ok, home_err = False, None
    for candidate in dict.fromkeys([base_url, toggle_www(base_url)]):
        try:
            http(candidate, country, DISCOVERY_TIMEOUT)
            home_ok, base_url, result.base_url = True, candidate, candidate
            break
        except Exception as e:                              # noqa: BLE001
            home_err = e
            if isinstance(e, HttpFetchError) and e.status is not None:
                break                                       # o servidor respondeu (403, 404...): a outra variante não ajuda
    responded = home_ok or (isinstance(home_err, HttpFetchError) and home_err.status is not None)

    # 2. Conectores de plataforma (Shopify, WooCommerce...): também com a página inicial recusada (403),
    #    porque os endpoints de API costumam estar menos protegidos que o HTML.
    if use_api and responded and _try_api(http, name, base_url, term, country, category, currency, result):
        return result
    if apis_only:
        result.state, result.detail = _failure_state(home_ok, home_err), "nenhum conector de plataforma respondeu"
        return result

    # 3. Descoberta por HTTP (SearchAction, OpenSearch, formulário, padrões comuns).
    if home_ok:
        tpl, how, n, why = _probe_with(lambda u: http(u, country, DISCOVERY_TIMEOUT), name, base_url, term, country, currency)
        if tpl:
            result.state, result.mode, result.template, result.how, result.n_products = ACTIVE, "http", tpl, how, n
            result.cfg = build_cfg(name, base_url, tpl, country, category, "http", currency)
            return result
        result.detail = why

    # 4. Browser (lento): só os modelos que o próprio site anuncia + 2 padrões comuns. Só em lojas que abriram por HTTP
    #    (a pesquisa é desenhada por JavaScript); uma loja que recusou (403, 429...) não é contornada com um browser.
    if browser_fetch is not None and home_ok:
        tpl, how, n, why = _probe_with(browser_fetch, name, base_url, term, country, currency, max_probes=BROWSER_PROBES)
        if tpl:
            result.state, result.mode, result.template, result.how, result.n_products = ACTIVE, "browser", tpl, how, n
            result.cfg = build_cfg(name, base_url, tpl, country, category, "browser", currency)
            return result
        result.detail = why or result.detail
        if not home_ok:
            result.state = BLOCKED if _failure_state(home_ok, home_err) == BLOCKED else (
                UNREACHABLE if "inacessível" in why else NO_SEARCH)
        return result

    if not home_ok:
        result.state, result.detail = _failure_state(home_ok, home_err), str(home_err)
    return result
