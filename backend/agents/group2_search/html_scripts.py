"""Leitura rápida de blocos <script> e contagem de preços SEM construir o DOM.

Construir o DOM de uma página de 4 a 5 MB com BeautifulSoup custa ~1 s de CPU (e as threads partilham o GIL,
por isso 32 sondagens em paralelo ficam em fila). Os dados estruturados (JSON-LD, JSON embebido) estão dentro de
blocos <script>, que se apanham com uma expressão regular em ~20 ms; o DOM só é construído quando a página
tem preços suficientes para ser uma listagem e é preciso detetar cartões."""
import re
from typing import Iterator

_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_PRICE = re.compile(r"\d{1,3}(?:[.\s]\d{3})*[.,]\d{2}\s*(?:€|eur\b|\$|£|usd\b|gbp\b)|(?:€|\$|£)\s*\d{1,3}(?:[.,]\d{3})*[.,]\d{2}", re.I)
MIN_PRICES = 5                      # uma listagem tem vários preços; menos que isto não precisa de análise de DOM


def script_blocks(html: str) -> Iterator[tuple[str, str]]:
    """(atributos, conteúdo) de cada <script>, pela ordem da página."""
    for m in _SCRIPT.finditer(html):
        yield m.group(1), m.group(2)


def looks_like_listing(html: str, minimum: int = MIN_PRICES) -> bool:
    """A página tem pelo menos `minimum` preços visíveis (€, $, £). Barato: uma passagem de regex."""
    count = 0
    for _ in _PRICE.finditer(html):
        count += 1
        if count >= minimum:
            return True
    return False
