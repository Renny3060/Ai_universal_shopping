"""Respeito pelo robots.txt das lojas (RESPECT_ROBOTS=true; recomendado em produção).

Segue o RFC 9309:
- 200: aplica as regras;  4xx (incl. 404 e 403): ficheiro "indisponível" -> tudo permitido;
- 5xx ou falha de rede: "inalcançável" -> nada permitido, só por RETRY_AFTER_S (não se insiste, nem se assume permissão).
Resultado em cache por origem durante TTL_S. Só decide se uma página pode ser lida: nunca contorna uma proibição.

Limite honesto: respeitar o robots.txt não substitui os termos de uso de cada loja nem o direito aplicável (bases de dados,
concorrência desleal, RGPD). Para um serviço comercial, ver DEPLOY.md (secção "Risco legal")."""
import threading
import time
from typing import Callable, Optional
from urllib.parse import urlsplit
import re
from dataclasses import dataclass, field

import httpx

from backend.config import settings

TTL_S = 24 * 3600
RETRY_AFTER_S = 600
MAX_BYTES = 512 * 1024
MAX_ORIGINS = 2000                  # tecto da cache (origens vêm de URLs externas): ao passar, descarta as expiradas e, se preciso, as mais antigas
FETCH_TIMEOUT_S = 5.0
DEFAULT_AGENT = "UniversalShoppingBot"


class RobotsDisallowed(Exception):
    """A loja não permite que esta página seja lida por robôs."""

    def __init__(self, url: str):
        super().__init__("A loja não permite pesquisa automática (robots.txt).")
        self.url = url


Fetcher = Callable[[str], tuple[Optional[int], str]]      # url do robots.txt -> (estado HTTP ou None se falhou, texto)


def _default_fetch(robots_url: str) -> tuple[Optional[int], str]:
    from backend.agents.group2_search.http_fetch import _guard_public_host        # recusa endereços internos (SSRF), também em redirecionamentos
    try:
        with httpx.Client(follow_redirects=True, timeout=FETCH_TIMEOUT_S, event_hooks={"request": [_guard_public_host]},
                          headers={"User-Agent": agent_string()}) as c:
            resp = c.get(robots_url)
            return resp.status_code, resp.text[:MAX_BYTES]
    except httpx.HTTPError:
        return None, ""


def agent_string() -> str:
    return settings.scraper_user_agent or f"{DEFAULT_AGENT}/1.0"


def agent_token() -> str:
    """Nome do robô para casar com as regras 'User-agent:' (primeira palavra do UA configurado, sem versão)."""
    first = (settings.scraper_user_agent or DEFAULT_AGENT).split()[0]
    return first.split("/")[0] or DEFAULT_AGENT


@dataclass
class _Rule:
    allow: bool
    pattern: str
    regex: "re.Pattern[str]"


@dataclass
class RobotRules:
    """Regras de um robots.txt já escolhidas para o NOSSO robô, avaliadas como no RFC 9309:
    a regra mais específica (padrão mais longo) ganha; em empate, Allow; `*` casa qualquer sequência e `$` fixa o fim."""
    rules: list[_Rule] = field(default_factory=list)

    @staticmethod
    def _compile(pattern: str) -> "re.Pattern[str]":
        anchored = pattern.endswith("$")
        body = pattern[:-1] if anchored else pattern
        rx = ".*".join(re.escape(part) for part in body.split("*"))
        return re.compile(rx + ("$" if anchored else ""))

    @classmethod
    def parse(cls, text: str, agent: str) -> "RobotRules":
        agent = agent.lower()
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []       # ([agentes], [(allow, padrão)])
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        in_rules = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if in_rules:                                              # um User-agent depois de regras abre um grupo novo
                    groups.append((agents, rules))
                    agents, rules, in_rules = [], [], False
                agents.append(value.lower())
            elif key in ("allow", "disallow"):
                in_rules = True
                if value:                                                 # "Disallow:" vazio = não proíbe nada
                    rules.append((key == "allow", value))
        if agents:
            groups.append((agents, rules))
        specific = [g for g in groups if any(a == agent or (a != "*" and a in agent) for a in g[0])]
        chosen = specific or [g for g in groups if "*" in g[0]]
        out = cls()
        for _, rs in chosen:
            for allow, pattern in rs:
                out.rules.append(_Rule(allow, pattern, cls._compile(pattern)))
        return out

    def can_fetch(self, url: str) -> bool:
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best: Optional[_Rule] = None
        for r in self.rules:
            if r.regex.match(path):
                if best is None or len(r.pattern) > len(best.pattern) or (len(r.pattern) == len(best.pattern) and r.allow and not best.allow):
                    best = r
        return True if best is None else best.allow


class RobotsPolicy:
    def __init__(self, fetcher: Optional[Fetcher] = None, clock: Callable[[], float] = time.monotonic):
        self._fetch = fetcher or _default_fetch
        self._clock = clock
        self._cache: dict[str, tuple[float, Optional[RobotRules], bool]] = {}      # origem -> (expira, regras, permite_tudo)
        self._lock = threading.Lock()

    def _load(self, origin: str) -> tuple[Optional[RobotRules], bool]:
        now = self._clock()
        with self._lock:
            hit = self._cache.get(origin)
            if hit and hit[0] > now:
                return hit[1], hit[2]
        status, text = self._fetch(f"{origin}/robots.txt")
        if status is None or status >= 500:
            parser, allow_all, ttl = None, False, RETRY_AFTER_S             # inalcançável: nada permitido por uns minutos
        elif status == 200:
            parser, allow_all, ttl = RobotRules.parse(text, agent_token()), False, TTL_S
        else:                                                               # 4xx: sem robots.txt utilizável -> permitido
            parser, allow_all, ttl = None, True, TTL_S
        with self._lock:
            if len(self._cache) >= MAX_ORIGINS and origin not in self._cache:
                for k in [k for k, v in self._cache.items() if v[0] <= now]:
                    del self._cache[k]
                while len(self._cache) >= MAX_ORIGINS:
                    del self._cache[next(iter(self._cache))]
            self._cache[origin] = (now + ttl, parser, allow_all)
        return parser, allow_all

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return False
        parser, allow_all = self._load(f"{parts.scheme}://{parts.netloc}")
        if allow_all:
            return True
        if parser is None:
            return False
        return parser.can_fetch(url)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


policy = RobotsPolicy()


def guard(url: str) -> None:
    """Levanta RobotsDisallowed se RESPECT_ROBOTS está ligado e o robots.txt da loja proíbe esta página."""
    if settings.respect_robots and not policy.allowed(url):
        raise RobotsDisallowed(url)
