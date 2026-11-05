"""Entradas hostis: texto abusivo do utilizador e páginas/APIs de lojas maliciosas ou avariadas. Nada pode demorar segundos,
rebentar com a app ou executar código."""
import json
import time

import pytest

from backend.agents.group1_input.request_parser import parse_request
from backend.agents.group2_search.aggregator import relevant
from backend.agents.group2_search.block_detector import detect_block
from backend.agents.group2_search.embedded_json import extract_embedded_products
from backend.agents.group2_search.jsonld import extract_products
from backend.agents.group2_search.official_apis import parse_bestbuy, parse_ebay
from backend.agents.group2_search.platform_apis import parse_response
from backend.agents.group2_search.public_apis import parse_cheapshark, parse_itunes, parse_steam

N = 4000
TEXTS = ["9" * N, "9," * (N // 2), "1 " * (N // 2), "9." * (N // 2) + "gb", "a" * N, " " * N, "€" * N, "até " * (N // 4), "com " * (N // 4),
         "1gb " * (N // 4), "ssd 1tb 500€ " * (N // 13), "(" * N, "\x00" * N, "😀" * N, "a-" * N]


@pytest.mark.parametrize("text", TEXTS, ids=[t[:8].replace("\x00", "NUL") for t in TEXTS])
def test_texto_abusivo_do_utilizador_e_rapido(text):
    t = time.perf_counter()
    parse_request(text)
    relevant(text, "ssd 1tb")
    assert time.perf_counter() - t < 1.5, "possível ReDoS"


NESTED = '<script type="application/ld+json">' + "[" * 5000 + "]" * 5000 + "</script>"
NEXT = '<script id="__NEXT_DATA__" type="application/json">' + '{"a":' * 4000 + "1" + "}" * 4000 + "</script>"
HTML = [NESTED, NEXT, "<div>" * 20000, "<script>" + "{" * 50000 + "</script>", '<a href="' + "a" * 200000 + '">x</a>', "<p " + "a=1 " * 50000 + ">"]


@pytest.mark.parametrize("html", HTML, ids=["jsonld-aninhado", "next-aninhado", "divs", "script", "href", "atributos"])
def test_pagina_hostil_nao_rebenta_nem_demora(html):
    t = time.perf_counter()
    for fn in (extract_products, extract_embedded_products):
        assert isinstance(fn(html, "https://x.pt"), list)
    detect_block(html)
    assert time.perf_counter() - t < 5


JUNK = [None, [], {}, "x", 123, {"items": "x"}, {"products": [None, 1, "a", {"price": {}}]}, [{"a": [{"a": []}]}] * 100,
        {"data": {"products": {"edges": [{"node": None}]}}}, {"items": [None, "a", 1]}]


@pytest.mark.parametrize("junk", JUNK, ids=[str(i) for i in range(len(JUNK))])
def test_respostas_de_api_malformadas_nao_rebentam(junk):
    d = junk if isinstance(junk, dict) else {}
    for plat in ("shopify", "woocommerce", "prestashop", "vtex", "magento"):
        assert isinstance(parse_response(plat, json.dumps(junk), "https://x.pt"), list)
    for fn, arg in ((parse_ebay, d), (parse_steam, d), (parse_itunes, d)):
        assert isinstance(fn(arg, "PT"), list)
    assert isinstance(parse_bestbuy(d), list) and isinstance(parse_cheapshark(junk), list)
