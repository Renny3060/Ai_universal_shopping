"""Agente 11 (Anti-Bloqueio): identidade de browser coerente.

Antes: um User-Agent aleatório (incluindo Firefox, com o motor Chromium) e nada mais. Os sites comparam o
User-Agent com os restantes cabeçalhos e com a língua do país; incoerências são o sinal mais barato de robô.
Agora o UA, os cabeçalhos 'sec-ch-ua' e a língua são coerentes entre si e com o país da loja.

Limite honesto: isto reduz bloqueios por regras simples; não vence Cloudflare/DataDome/captchas, e
não tenta. Lojas que bloqueiam ficam marcadas (store_health) e têm ligação direta na interface."""
import random
import time

# Só Chromium: é o motor que o Playwright lança, por isso o UA tem de ser Chrome/Edge.
_CHROME_VERSIONS = ("128", "129", "130", "131")

USER_AGENTS = [
    f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{v}.0.0.0 Safari/537.36"
    for v in _CHROME_VERSIONS
] + [
    f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{v}.0.0.0 Safari/537.36 Edg/{v}.0.0.0"
    for v in _CHROME_VERSIONS[-2:]
]

# Língua preferida por país da loja (a loja serve melhor, e com menos desconfiança, a sua própria língua).
ACCEPT_LANGUAGE = {
    "PT": "pt-PT,pt;q=0.9,en;q=0.8", "BR": "pt-BR,pt;q=0.9,en;q=0.8",
    "ES": "es-ES,es;q=0.9,en;q=0.8", "FR": "fr-FR,fr;q=0.9,en;q=0.8",
    "DE": "de-DE,de;q=0.9,en;q=0.8", "AT": "de-AT,de;q=0.9,en;q=0.8", "CH": "de-CH,de;q=0.9,en;q=0.8",
    "IT": "it-IT,it;q=0.9,en;q=0.8", "NL": "nl-NL,nl;q=0.9,en;q=0.8", "BE": "nl-BE,nl;q=0.9,fr;q=0.8,en;q=0.7",
    "PL": "pl-PL,pl;q=0.9,en;q=0.8", "CZ": "cs-CZ,cs;q=0.9,en;q=0.8", "GR": "el-GR,el;q=0.9,en;q=0.8",
    "SE": "sv-SE,sv;q=0.9,en;q=0.8", "US": "en-US,en;q=0.9", "GB": "en-GB,en;q=0.9",
    "CA": "en-CA,en;q=0.9,fr;q=0.8", "AU": "en-AU,en;q=0.9", "IE": "en-IE,en;q=0.9",
}


def random_user_agent() -> str:
    return random.choice(USER_AGENTS)


def browser_headers(country: str = "PT", user_agent: str | None = None) -> dict[str, str]:
    """Cabeçalhos de um Chrome real a navegar. 'sec-ch-ua' acompanha a versão do User-Agent."""
    ua = user_agent or random_user_agent()
    version = ua.split("Chrome/")[1].split(".")[0] if "Chrome/" in ua else "130"
    brand = "Microsoft Edge" if "Edg/" in ua else "Google Chrome"
    return {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": ACCEPT_LANGUAGE.get(country.upper(), "en-US,en;q=0.9"),
        "Accept-Encoding": "gzip, deflate",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "sec-ch-ua": f'"Chromium";v="{version}", "Not=A?Brand";v="24", "{brand}";v="{version}"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }


def polite_delay(min_s: float = 1.0, max_s: float = 3.0) -> None:
    time.sleep(random.uniform(min_s, max_s))
