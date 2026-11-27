"""Descobre como pesquisar numa loja SEM a configurar à mão.

O método antigo (escrever na caixa de pesquisa com um browser e ler o URL) funcionou em 1 de 24 lojas
novas: falha quando a caixa não é encontrada ou a pesquisa não muda o URL. Aqui usam-se, por ordem,
as formas PADRÃO que os sites publicam para isto:

1. schema.org `SearchAction` no JSON-LD (urlTemplate com {search_term_string});
2. OpenSearch (`<link rel="search">` -> ficheiro XML com o modelo do URL);
3. formulário GET de pesquisa no HTML (action + nome do campo);
4. padrões comuns de URL (/search?q=, /?s=, /catalogsearch/result/?q=, ...), validados pelo conteúdo.

Funções puras sobre HTML/XML (testáveis sem rede); a rede entra só em `discover_template`."""
import json
import re
from typing import Callable, Optional
from urllib.parse import quote_plus, urljoin, urlsplit

from bs4 import BeautifulSoup

PLACEHOLDER = "{q}"
SEARCH_FIELDS = ("q", "query", "s", "search", "keyword", "keywords", "term", "text", "k", "searchterm",
                 "search_query", "searchtext", "qs", "ss", "string", "p")
COMMON_PATTERNS = (
    "/search?q={q}", "/search?query={q}", "/search/?q={q}", "/?s={q}", "/?s={q}&post_type=product",
    "/catalogsearch/result/?q={q}", "/pesquisa?q={q}", "/pesquisa?search={q}", "/pesquisa/?q={q}",
    "/busca?q={q}", "/busca?search={q}", "/buscar?q={q}", "/recherche?q={q}", "/suche?q={q}",
    "/zoeken?q={q}", "/cerca?q={q}", "/szukaj?q={q}", "/s?k={q}", "/search?type=product&q={q}",
    "/index.php?route=product/search&search={q}", "/shop/search?q={q}", "/products?q={q}",
    "/catalog/search?q={q}", "/search.php?search_query={q}", "/search?searchTerm={q}",
)
_TERM_PLACEHOLDERS = re.compile(r"\{(?:search_term_string|searchTerms|search_term|query|q|term|keywords?|s)\??\}", re.I)


def _only_q_braces(url: Optional[str]) -> Optional[str]:
    """Os modelos passam por str.format: um site não pode meter lá {x.__class__} nem {chaves} soltas. Só {q} é aceite."""
    if url is None:
        return None
    return url if "{" not in url.replace(PLACEHOLDER, "") and "}" not in url.replace(PLACEHOLDER, "") else None


def _to_template(raw: str, base_url: str) -> Optional[str]:
    """URL com o marcador do site -> modelo com {q}. None se não tem marcador reconhecível."""
    if not _TERM_PLACEHOLDERS.search(raw):
        return None
    url = urljoin(base_url, _TERM_PLACEHOLDERS.sub(PLACEHOLDER, raw))
    return _only_q_braces(url) if urlsplit(url).scheme in ("http", "https") else None


def template_from_jsonld(html: str, base_url: str) -> Optional[str]:
    """schema.org SearchAction: {"potentialAction": {"@type": "SearchAction", "target": ".../?q={search_term_string}"}}"""
    soup = BeautifulSoup(html, "lxml")
    for script in soup.find_all("script", type=re.compile("ld\\+json", re.I)):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (ValueError, RecursionError):      # JSON hostil aninhado a milhares de níveis
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                action = node.get("potentialAction")
                for a in (action if isinstance(action, list) else [action]):
                    if isinstance(a, dict) and "SearchAction" in str(a.get("@type")):
                        target = a.get("target")
                        if isinstance(target, dict):
                            target = target.get("urlTemplate") or target.get("url")
                        if isinstance(target, str):
                            found = _to_template(target, base_url)
                            if found:
                                return found
                stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
    return None


def opensearch_url(html: str, base_url: str) -> Optional[str]:
    """Endereço do ficheiro OpenSearch, se a página o anuncia."""
    soup = BeautifulSoup(html, "lxml")
    for link in soup.find_all("link", rel=True):
        rel = " ".join(link["rel"]) if isinstance(link["rel"], list) else link["rel"]
        if "search" in rel.lower() and "opensearch" in (link.get("type") or "").lower() and link.get("href"):
            return urljoin(base_url, link["href"])
    return None


def template_from_opensearch(xml: str, base_url: str) -> Optional[str]:
    soup = BeautifulSoup(xml, "xml")
    for url in soup.find_all("Url"):
        if (url.get("type") or "").lower().startswith("text/html") and url.get("method", "get").lower() == "get":
            tpl = url.get("template") or ""
            found = _to_template(tpl, base_url)
            if found:
                return found
    return None


def template_from_form(html: str, base_url: str) -> Optional[str]:
    """Primeiro formulário GET com um campo de texto de pesquisa. Mantém os campos escondidos
    (ex.: post_type=product) e põe {q} no campo de pesquisa."""
    soup = BeautifulSoup(html, "lxml")
    forms = soup.find_all("form")
    forms.sort(key=lambda f: 0 if (f.get("role") == "search" or "search" in " ".join(f.get("class", [])).lower()
                                   or "search" in (f.get("id") or "").lower()) else 1)
    for form in forms:
        if (form.get("method") or "get").lower() != "get":
            continue
        field = None
        for inp in form.find_all("input"):
            itype = (inp.get("type") or "text").lower()
            name = inp.get("name")
            if name and itype in ("text", "search") and (itype == "search" or name.lower() in SEARCH_FIELDS):
                field = name
                break
        if not field:
            continue
        action = urljoin(base_url, form.get("action") or "")
        if urlsplit(action).scheme not in ("http", "https"):
            continue
        params = [f"{quote_plus(field)}={PLACEHOLDER}"]
        for inp in form.find_all("input", type="hidden"):
            if inp.get("name") and inp.get("value") is not None:
                params.append(f"{quote_plus(inp['name'])}={quote_plus(inp['value'])}")
        sep = "&" if "?" in action else "?"
        return _only_q_braces(action + sep + "&".join(params))
    return None


def candidate_templates(base_url: str) -> list[str]:
    base = base_url.rstrip("/")
    return [base + p for p in COMMON_PATTERNS]


def same_site(url: str, base_url: str) -> bool:
    """O endereço pertence ao mesmo site (mesmo domínio ou subdomínio, ignorando 'www.').
    Um site não pode mandar-nos pesquisar noutro domínio (evita desvios para destinos arbitrários)."""
    a = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    b = (urlsplit(base_url).hostname or "").lower().removeprefix("www.")
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


def fill(template: str, term: str) -> str:
    return template.replace(PLACEHOLDER, quote_plus(term))


def discover_template(
    base_url: str,
    term: str,
    fetch: Callable[[str], str],
    count_products: Callable[[str], int],
    min_products: int = 3,
    max_probes: int = 10,
) -> tuple[Optional[str], str, int]:
    """Devolve (modelo com {q}, como foi descoberto, nº de produtos), ou (None, motivo, 0).

    fetch(url) -> html (levanta exceção se falhar); count_products(html) -> nº de produtos legíveis.
    O modelo só é aceite se a pesquisa de `term` devolver pelo menos `min_products` produtos."""
    tried: set[str] = set()

    def check(template: str, how: str) -> Optional[tuple[str, str, int]]:
        if template in tried or not same_site(template, base_url):
            return None
        tried.add(template)
        try:
            n = count_products(fetch(fill(template, term)))
        except Exception:
            return None
        return (template, how, n) if n >= min_products else None

    try:
        home = fetch(base_url)
    except Exception as e:
        return None, f"página inicial inacessível ({type(e).__name__})", 0

    standard: list[tuple[str, str]] = []
    for how, tpl in (("SearchAction", template_from_jsonld(home, base_url)),):
        if tpl:
            standard.append((tpl, how))
    os_url = opensearch_url(home, base_url)
    if os_url:
        try:
            tpl = template_from_opensearch(fetch(os_url), base_url)
            if tpl:
                standard.append((tpl, "OpenSearch"))
        except Exception:
            pass
    tpl = template_from_form(home, base_url)
    if tpl:
        standard.append((tpl, "formulário"))

    for tpl, how in standard:
        got = check(tpl, how)
        if got:
            return got
    for probes, tpl in enumerate(candidate_templates(base_url)):
        if probes >= max_probes:
            break
        got = check(tpl, "padrão comum")
        if got:
            return got
    return None, "nenhum método encontrou uma pesquisa com produtos legíveis", 0
