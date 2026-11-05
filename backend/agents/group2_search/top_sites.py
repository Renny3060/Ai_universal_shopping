"""As maiores lojas do mundo: ligação direta à pesquisa de cada uma + estado de leitura dentro da app.

Não existe uma lista oficial das "100 maiores lojas"; `catalog/top100_world.csv` é uma seleção aproximada (por volume
de vendas e tráfego, de memória, não verificada: o ranking pode não ser exato). As maiores são também as que
mais bloqueiam leitura automática, por isso o acesso é feito por duas vias legítimas:
1. LIGAÇÃO DIRETA: abre a pesquisa na própria loja, com o termo já preenchido (garantida para todas, sem contornar nada);
2. RESULTADOS NA APP: quando a loja é lida por HTTP/API (STORES) ou há API oficial/Google Shopping.
Os modelos de URL vêm da memória e podem ficar desatualizados: se a pesquisa não abrir, a loja mudou o endereço."""
import csv
import re
import socket
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus, urlsplit

from backend.config import BASE_DIR
from backend.services.regions import country_region

CATALOG = BASE_DIR / "catalog" / "top100_world.csv"
CATEGORIES = {"ge": "Geral", "hw": "Informática", "el": "Eletrónica", "mt": "Motos", "au": "Carros", "ca": "Casa e bricolage",
              "sp": "Desporto", "mo": "Moda", "sa": "Saúde e beleza", "li": "Jogos e livros"}
REGION_LABELS = {"PT": "Portugal", "EU": "Europa", "US": "EUA", "WORLD": "Resto do mundo"}


@dataclass(frozen=True)
class TopSite:
    rank: int
    name: str
    domain: str
    country: str
    cat: str
    search: str

    @property
    def region(self) -> str:
        r = country_region(self.country)
        return "EU" if r == "PT" and self.country != "PT" else r

    @property
    def category(self) -> str:
        return CATEGORIES.get(self.cat, "Geral")


def slugify(term: str) -> str:
    t = unicodedata.normalize("NFKD", term.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def load_top_sites(path: Optional[Path] = None) -> list[TopSite]:
    """Lê o catálogo. Linhas inválidas (sem domínio, sem {q}/{slug}, URL não https) são ignoradas em silêncio
    aqui e apanhadas pelo teste do catálogo."""
    sites: list[TopSite] = []
    with open(path or CATALOG, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                site = TopSite(int(r["rank"]), r["name"].strip(), r["domain"].strip().lower(), r["country"].strip().upper(),
                               r["cat"].strip(), r["search"].strip())
            except (KeyError, ValueError, AttributeError):
                continue
            if site.domain and urlsplit(site.search).scheme == "https" and ("{q}" in site.search or "{slug}" in site.search):
                sites.append(site)
    return sorted(sites, key=lambda s: s.rank)


def search_link(site: TopSite, term: str) -> str:
    """Endereço da pesquisa de `term` na loja. Sem termo, devolve a página inicial da loja."""
    term = (term or "").strip()
    if not term:
        return f"https://{site.domain}/"
    return site.search.replace("{q}", quote_plus(term)).replace("{slug}", slugify(term) or quote_plus(term))


def _host(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def in_app_status(site: TopSite, stores: dict) -> str:
    """'app' se a loja já é lida pela própria app (loja ativa com este domínio), senão 'link'."""
    for cfg in stores.values():
        if cfg.get("partial"):              # serviço parcial (ex.: App Store só tem aplicações): não é a loja principal
            continue
        host = _host(cfg.get("base_url", ""))
        if host and (host == site.domain or host.endswith("." + site.domain) or site.domain.endswith("." + host)):
            return "app"
    return "link"


def filter_sites(sites: list[TopSite], regions: Optional[list[str]] = None, categories: Optional[list[str]] = None,
                 text: str = "") -> list[TopSite]:
    text = text.strip().lower()
    out = []
    for s in sites:
        if regions and s.region not in regions:
            continue
        if categories and s.cat not in categories and s.cat != "ge":          # lojas gerais servem qualquer categoria
            continue
        if text and text not in s.name.lower() and text not in s.domain:
            continue
        out.append(s)
    return out


def check_domains(sites: list[TopSite], timeout: float = 4.0) -> dict[str, bool]:
    """Quais domínios resolvem em DNS (apanha domínios inexistentes). Não faz pedidos às lojas."""
    socket.setdefaulttimeout(timeout)
    result: dict[str, bool] = {}
    for s in sites:
        ok = False
        for host in (s.domain, f"www.{s.domain}"):            # alguns só existem com "www."
            try:
                socket.getaddrinfo(host, 443)
                ok = True
                break
            except OSError:
                continue
        result[s.domain] = ok
    return result
