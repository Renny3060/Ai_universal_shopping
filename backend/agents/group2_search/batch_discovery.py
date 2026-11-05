import csv
import re
from pathlib import Path
from urllib.parse import urlsplit

# Termo de teste por categoria e língua do país da loja. Só palavras comuns e genéricas:
# o objetivo é a loja devolver muitos produtos, para testar JSON-LD e pistas de CSS.
TERMS: dict[str, dict[str, str]] = {
    "hardware": {"pt": "ssd 1tb", "es": "ssd 1tb", "fr": "ssd 1to", "de": "ssd 1tb", "en": "ssd 1tb",
                 "it": "ssd 1tb", "nl": "ssd 1tb"},
    "eletronica": {"pt": "televisão", "es": "televisor", "fr": "télévision", "de": "fernseher",
                   "en": "television", "it": "televisore", "nl": "televisie"},
    "moto": {"pt": "capacete moto", "es": "casco moto", "fr": "casque moto", "de": "motorradhelm",
             "en": "motorcycle helmet", "it": "casco moto", "nl": "motorhelm"},
    "auto": {"pt": "pneus", "es": "neumáticos", "fr": "pneus", "de": "reifen", "en": "tires",
             "it": "pneumatici", "nl": "banden"},
    "casa": {"pt": "aspirador", "es": "aspirador", "fr": "aspirateur", "de": "staubsauger",
             "en": "vacuum cleaner", "it": "aspirapolvere", "nl": "stofzuiger"},
    "desporto": {"pt": "sapatilhas", "es": "zapatillas", "fr": "baskets", "de": "sneaker",
                 "en": "running shoes", "it": "scarpe da corsa", "nl": "hardloopschoenen"},
    "moda": {"pt": "sapatilhas", "es": "zapatillas", "fr": "baskets", "de": "sneaker",
             "en": "sneakers", "it": "sneakers", "nl": "sneakers"},
    "saude": {"pt": "champô", "es": "champú", "fr": "shampoing", "de": "shampoo", "en": "shampoo",
              "it": "shampoo", "nl": "shampoo"},
    "livros": {"pt": "lego", "es": "lego", "fr": "lego", "de": "lego", "en": "lego", "it": "lego", "nl": "lego"},
}
# Língua do site por país. País fora da lista: português (comportamento antigo, mantido).
COUNTRY_LANG = {
    "PT": "pt", "BR": "pt", "ES": "es", "MX": "es", "AR": "es", "CL": "es", "CO": "es",
    "FR": "fr", "DE": "de", "AT": "de", "CH": "de", "IT": "it", "NL": "nl", "BE": "nl",
    "US": "en", "GB": "en", "UK": "en", "IE": "en", "CA": "en", "AU": "en", "NZ": "en", "IN": "en",
    "SG": "en", "ZA": "en", "AE": "en", "JP": "en", "CN": "en", "KR": "en", "HK": "en", "TW": "en",
    "SE": "en", "DK": "en", "NO": "en", "FI": "en", "PL": "en", "CZ": "en", "RO": "en", "GR": "en",
}

# Estados possíveis de uma loja depois de testada
OK_JSONLD = "ok_jsonld"            # pronta: só search_url e base_url
NEEDS_CSS = "precisa_css"          # pesquisa funciona, mas sem JSON-LD: seletores a partir do HTML
BLOCKED = "bloqueada"              # desafio anti-bot
NO_BOX = "sem_caixa"               # não encontrei a caixa de pesquisa
NO_TERM_IN_URL = "sem_termo_no_url"  # pesquisa por POST/JavaScript
OPEN_ERROR = "erro_abertura"       # domínio não abre (pode estar inventado ou em baixo)


def category_key(categoria: str) -> str:
    c = categoria.lower()
    if "hardware" in c or "inform" in c:
        return "hardware"
    if "eletr" in c:
        return "eletronica"
    if "moto" in c:
        return "moto"
    if "carro" in c or "auto" in c or "peças" in c or "pecas" in c:
        return "auto"
    if "casa" in c or "jardim" in c:
        return "casa"
    if "desporto" in c or "outdoor" in c:
        return "desporto"
    if "moda" in c or "calçado" in c or "calcado" in c:
        return "moda"
    if "super" in c or "saúde" in c or "saude" in c or "beleza" in c:
        return "saude"
    return "livros"


def term_for(categoria: str, pais: str) -> str:
    lang = COUNTRY_LANG.get(pais.strip().upper(), "pt")
    return TERMS[category_key(categoria)][lang]


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def read_candidates(path: Path) -> list[dict]:
    """Lê o CSV do Gemini (UTF-8, com ou sem BOM). Ignora linhas sem URL http(s)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        if re.match(r"^https?://", r.get("url_inicial", "")):
            out.append(r)
    return out


def drop_known(rows: list[dict], known_hosts: set[str]) -> list[dict]:
    """Tira lojas repetidas (mesmo domínio) e as que já estão em STORES."""
    seen = set(known_hosts)
    out = []
    for r in rows:
        h = host_of(r["url_inicial"])
        if h in seen:
            continue
        seen.add(h)
        out.append(r)
    return out


def known_hosts_from_stores(stores: dict) -> set[str]:
    return {host_of(cfg["base_url"]) for cfg in stores.values() if cfg.get("base_url")}


def classify(*, opened: bool, blocked: bool, found_box: bool, has_template: bool, n_products: int) -> str:
    if not opened:
        return OPEN_ERROR
    if blocked:
        return BLOCKED
    if not found_box:
        return NO_BOX
    if not has_template:
        return NO_TERM_IN_URL
    return OK_JSONLD if n_products > 0 else NEEDS_CSS

# ---------- Catálogo compacto (catalog/lojas_extra.txt) ----------
CATALOG_CATEGORIES = {
    "hw": "Hardware e Informática", "el": "Eletrónica", "mt": "Motos e acessórios",
    "au": "Carros e peças", "ca": "Casa e jardim", "sp": "Desporto e outdoor",
    "mo": "Moda e calçado", "sa": "Saúde e beleza", "li": "Livros e brinquedos",
}
CANDIDATE_FIELDS = ["nome", "url_inicial", "pais", "categoria", "tipo", "risco_bloqueio", "confianca"]
_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")


def parse_catalog(text: str) -> tuple[list[dict], list[str]]:
    """Lê 'nome|domínio|país|categoria' (uma por linha; '#' é comentário). Devolve (candidatas, erros).
    Linhas inválidas vão para os erros em vez de serem ignoradas em silêncio."""
    rows: list[dict] = []
    errors: list[str] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 4:
            errors.append(f"linha {n}: esperava 4 campos separados por '|': {line!r}")
            continue
        name, domain, country, cat = parts
        domain = domain.lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
        if not name or not _DOMAIN.match(domain):
            errors.append(f"linha {n}: domínio inválido: {domain!r}")
        elif not re.fullmatch(r"[A-Za-z]{2}", country):
            errors.append(f"linha {n}: país inválido: {country!r}")
        elif cat not in CATALOG_CATEGORIES:
            errors.append(f"linha {n}: categoria desconhecida: {cat!r}")
        else:
            rows.append({
                "nome": name, "url_inicial": f"https://{domain}/", "pais": country.upper(),
                "categoria": CATALOG_CATEGORIES[cat], "tipo": "loja", "risco_bloqueio": "desconhecido",
                "confianca": "nao_verificada",
            })
    return rows, errors


def count_by_region(rows: list[dict]) -> dict[str, int]:
    """Candidatas por região (PT / EU / US / WORLD)."""
    from backend.services.regions import country_region
    out = {"PT": 0, "EU": 0, "US": 0, "WORLD": 0}
    for r in rows:
        out[country_region(r.get("pais"))] += 1
    return out
