import json

import httpx
import pytest

from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.services import currency as fx

ECB = """<?xml version="1.0"?><gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"><Cube><Cube time="2026-11-03">
<Cube currency="USD" rate="1.1000"/><Cube currency="GBP" rate="0.8000"/><Cube currency="JPY" rate="150.00"/>
<Cube currency="CHF" rate="0.9500"/><Cube currency="SEK" rate="11.0000"/><Cube currency="NOK" rate="11.5000"/>
<Cube currency="DKK" rate="7.4600"/><Cube currency="PLN" rate="4.3000"/><Cube currency="CZK" rate="25.0000"/>
<Cube currency="CAD" rate="1.5000"/><Cube currency="AUD" rate="1.6500"/></Cube></Cube></gesmes:Envelope>"""


def test_parse_ecb():
    r = fx.parse_ecb(ECB)
    assert r["USD"] == 1.1 and r["EUR"] == 1.0 and len(r) == 12
    assert fx.parse_ecb("<html>nada</html>") == {}


def test_to_eur_com_taxas_dadas():
    table = {"rates": {"EUR": 1.0, "USD": 1.1}}
    assert fx.to_eur(110, "usd", table) == (100.0, 1.1)
    assert fx.to_eur(50, None, table) == (50.0, 1.0)         # sem moeda: EUR
    assert fx.to_eur(50, "XYZ", table) is None              # desconhecida


def test_sem_ficheiro_nem_rede_usa_taxas_de_reserva(tmp_path):
    r = fx.get_rates(tmp_path / "nao-existe.json", allow_refresh=False)
    assert r["source"] == "aproximadas" and r["rates"]["USD"] == fx.FALLBACK_RATES["USD"]


def test_taxas_guardadas_frescas_e_antigas(tmp_path):
    f = tmp_path / "fx.json"
    f.write_text(json.dumps({"fetched_at": 1000, "rates": {"USD": 2.0}}))
    fresh = fx.get_rates(f, now=1000 + 60, allow_refresh=False)
    assert fresh["source"] == "ECB" and fresh["rates"]["USD"] == 2.0
    old = fx.get_rates(f, now=1000 + fx.MAX_AGE_S + 1, allow_refresh=False)
    assert old["source"] == "ECB (antigas)" and old["rates"]["USD"] == 2.0     # usa as antigas, avisa


def test_refresh_do_bce(monkeypatch, tmp_path):
    monkeypatch.undo()                                       # o conftest desliga refresh; aqui queremos o real com HTTP falso
    monkeypatch.setattr(fx, "httpx", type("H", (), {
        "get": staticmethod(lambda *a, **k: httpx.Response(200, text=ECB, request=httpx.Request("GET", fx.ECB_URL))),
        "HTTPError": httpx.HTTPError}))
    f = tmp_path / "fx.json"
    assert fx.refresh(f, now=5000) is True
    saved = json.loads(f.read_text())
    assert saved["source"] == "ECB" and saved["rates"]["GBP"] == 0.8 and saved["fetched_at"] == 5000


def test_refresh_falha_sem_estragar_o_ficheiro(monkeypatch, tmp_path):
    monkeypatch.undo()
    f = tmp_path / "fx.json"
    f.write_text(json.dumps({"fetched_at": 1, "rates": {"USD": 3.0}}))

    def boom(*a, **k):
        raise httpx.ConnectError("sem rede")
    monkeypatch.setattr(fx.httpx, "get", boom)
    assert fx.refresh(f) is False
    assert json.loads(f.read_text())["rates"]["USD"] == 3.0
    monkeypatch.setattr(fx.httpx, "get", lambda *a, **k: httpx.Response(200, text="<x/>", request=httpx.Request("GET", "http://x")))
    assert fx.refresh(f) is False                           # resposta sem taxas também não conta


def test_moeda_por_pais():
    assert [fx.currency_for_country(c) for c in ["US", "gb", "JP", "PT", "XX", None]] == ["USD", "GBP", "JPY", "EUR", "EUR", "EUR"]


# ---------- no scraper ----------
CFG = {"search_url": "https://shop.us/s?q={q}", "base_url": "https://shop.us", "card": "div.c", "title": "h3",
       "price": ".p", "link": "a", "country": "US", "currency": "USD"}


def page(*prices):
    return "".join(f'<div class="c"><h3>SSD {i}</h3><span class="p">${p}</span><a href="/{i}">x</a></div>'
                   for i, p in enumerate(prices))


def test_scraper_converte_usd_para_eur_e_guarda_o_original():
    items = ConfigurableScraper("shop_us", CFG).parse(page("108.00", "216.00"))
    rate = fx.FALLBACK_RATES["USD"]
    assert [i.currency for i in items] == ["EUR", "EUR"]
    assert items[0].price == round(108 / rate, 2) and items[0].original_price == 108.0 and items[0].original_currency == "USD"


def test_scraper_eur_nao_e_tocado_e_nao_usa_taxas(monkeypatch):
    monkeypatch.setattr(fx, "get_rates", lambda *a, **k: pytest.fail("não devia pedir taxas"))
    items = ConfigurableScraper("shop_pt", {**CFG, "currency": "EUR", "country": "PT"}).parse(page("59.90"))
    assert items[0].price == 59.9 and items[0].original_price is None


def test_scraper_descarta_moeda_desconhecida():
    items = ConfigurableScraper("shop_x", {**CFG, "currency": "ZZZ"}).parse(page("10.00", "20.00"))
    assert items == []


def test_falha_do_bce_nao_repete_o_pedido_logo(monkeypatch, tmp_path):
    """Sem rede, cada conversão não pode bloquear 6 s a tentar o BCE outra vez: espera RETRY_AFTER_FAIL_S."""
    monkeypatch.undo()                                       # o conftest desliga refresh; aqui queremos o real
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise httpx.ConnectError("sem rede")

    monkeypatch.setattr(fx.httpx, "get", boom)
    monkeypatch.setattr(fx, "_last_fail", float("-inf"))
    f = tmp_path / "fx.json"
    f.write_text(json.dumps({"fetched_at": 1000, "rates": {"USD": 2.0}}))
    for _ in range(3):
        r = fx.get_rates(f, now=1000 + fx.MAX_AGE_S + 5)
    assert len(calls) == 1
    assert r["source"] == "ECB (antigas)"


def test_refresh_escreve_o_ficheiro_por_inteiro_e_sem_temporarios(monkeypatch, tmp_path):
    monkeypatch.undo()

    class R:
        text = ECB

        def raise_for_status(self):
            pass

    monkeypatch.setattr(fx.httpx, "get", lambda *a, **k: R())
    f = tmp_path / "fx.json"
    assert fx.refresh(f, now=5.0) is True
    assert json.loads(f.read_text())["rates"]["USD"] == 1.1
    assert [p.name for p in tmp_path.iterdir()] == ["fx.json"]
