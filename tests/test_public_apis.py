import httpx
import pytest

from backend.agents.group2_search import official_apis as oa
from backend.agents.group2_search import public_apis as pa
from backend.agents.group2_search.official_apis import OfficialApiScraper, official_stores
from backend.agents.group3_logic.pipeline import run_group3
from backend.schemas.product import ProductResult

STEAM = {"total": 3, "items": [
    {"type": "app", "name": "ELDEN RING", "id": 1245620, "price": {"currency": "EUR", "initial": 5999, "final": 4799},
     "tiny_image": "https://shared.akamai.steamstatic.com/a.jpg"},
    {"type": "app", "name": "Elden Ring Demo", "id": 5, "price": None},                    # grátis: sem preço
    {"type": "app", "name": "Elden Soundtrack", "id": 6, "price": {"currency": "EUR", "initial": 0, "final": 0}}]}

GOG = {"products": [
    {"id": "1", "title": "The Elder Scrolls III: Morrowind GOTY", "storeLink": "https://www.gog.com/en/game/morrowind",
     "price": {"final": "5,99 €", "finalMoney": {"amount": "5.99", "currency": "EUR"}}, "coverHorizontal": "https://images.gog.com/a.jpg"},
    {"id": "2", "title": "Sem preço", "storeLink": "https://www.gog.com/en/game/x", "price": {}}]}

CHEAP = [{"gameID": "236717", "external": "ELDEN RING", "cheapest": "52.89", "cheapestDealID": "0yH%2B27", "thumb": "https://x/t.jpg"},
         {"gameID": "9", "external": "Sem oferta", "cheapest": "0.00", "cheapestDealID": "abc"}]

ITUNES = {"results": [
    {"trackId": 479516143, "trackName": "Minecraft", "price": 6.99, "currency": "EUR",
     "trackViewUrl": "https://apps.apple.com/pt/app/minecraft/id479516143?uo=4", "artworkUrl100": "https://a/i.png", "sellerName": "Mojang"},
    {"trackId": 2, "trackName": "App grátis", "price": 0.0, "currency": "EUR", "trackViewUrl": "https://apps.apple.com/x"}]}

SERPAPI = {"shopping_results": [
    {"product_id": "1", "title": "Samsung SSD 1TB 980", "price": "€79,90", "extracted_price": 79.9, "source": "PCDiga",
     "link": "https://www.pcdiga.com/ssd", "thumbnail": "https://t/1.jpg", "rating": 4.6},
    {"title": "Kingston NV2 1TB", "price": "$64.99", "source": "Amazon.com", "product_link": "https://www.google.com/shopping/product/1"},
    {"title": "Sem link", "price": "€10", "extracted_price": 10.0}]}

SERPER = {"shopping": [
    {"title": "WD Blue SSD 1TB", "source": "Worten", "link": "https://www.worten.pt/p/wd", "price": "69,90 €", "imageUrl": "https://i/w.jpg", "rating": 4.4},
    {"title": "Sem preço", "source": "X", "link": "https://x.com/p", "price": ""}]}

BOOKS = {"items": [
    {"id": "b1", "volumeInfo": {"title": "Harry Potter", "subtitle": "e a Pedra Filosofal", "imageLinks": {"thumbnail": "https://b/1.jpg"}},
     "saleInfo": {"saleability": "FOR_SALE", "retailPrice": {"amount": 9.99, "currencyCode": "EUR"}, "buyLink": "https://play.google.com/store/books/details?id=b1"}},
    {"id": "b2", "volumeInfo": {"title": "Não à venda"}, "saleInfo": {"saleability": "NOT_FOR_SALE"}}]}

ETSY = {"results": [
    {"listing_id": 11, "title": "Caneca artesanal", "url": "https://www.etsy.com/listing/11/caneca?ref=x", "price": {"amount": 1850, "divisor": 100, "currency_code": "EUR"},
     "images": [{"url_170x135": "https://i.etsystatic.com/a.jpg"}]},
    {"listing_id": 12, "title": "Sem preço", "url": "https://www.etsy.com/listing/12"}]}


def titles(items):
    return [i["title"] for i in items]


def test_steam_preco_em_centimos_e_sem_gratis():
    items = pa.parse_steam(STEAM, "PT")
    assert titles(items) == ["ELDEN RING"] and items[0]["price"] == 47.99 and items[0]["url"] == "https://store.steampowered.com/app/1245620/"


def test_gog():
    items = pa.parse_gog(GOG, "PT")
    assert titles(items) == ["The Elder Scrolls III: Morrowind GOTY"] and items[0]["price"] == 5.99 and items[0]["image"].startswith("https://images.gog.com")


def test_cheapshark_em_usd_e_ligacao_de_redirecionamento():
    items = pa.parse_cheapshark(CHEAP)
    assert titles(items) == ["ELDEN RING"] and items[0]["currency"] == "USD" and items[0]["url"] == "https://www.cheapshark.com/redirect?dealID=0yH%2B27"
    assert pa.parse_cheapshark({"erro": 1}) == []


def test_itunes_sem_gratis_e_sem_parametros_de_rastreio():
    items = pa.parse_itunes(ITUNES, "PT")
    assert titles(items) == ["Minecraft"] and items[0]["url"] == "https://apps.apple.com/pt/app/minecraft/id479516143"


def test_serpapi_moeda_pela_etiqueta_e_loja_de_origem():
    items = pa.parse_serpapi(SERPAPI, "PT")
    assert titles(items) == ["Samsung SSD 1TB 980", "Kingston NV2 1TB"]                     # sem link fica de fora
    assert items[0]["seller"] == "PCDiga" and items[0]["currency"] == "EUR" and items[0]["seller_rating"] == 4.6
    assert items[1]["currency"] == "USD" and items[1]["price"] == 64.99 and items[1]["seller"] == "Amazon.com"


def test_serper():
    items = pa.parse_serper(SERPER, "PT")
    assert titles(items) == ["WD Blue SSD 1TB"] and items[0]["price"] == 69.9 and items[0]["seller"] == "Worten"


def test_google_books_so_o_que_esta_a_venda():
    items = pa.parse_googlebooks(BOOKS, "PT")
    assert titles(items) == ["Harry Potter: e a Pedra Filosofal"] and items[0]["price"] == 9.99


def test_etsy_preco_com_divisor_e_sem_rastreio():
    items = pa.parse_etsy(ETSY, "PT")
    assert titles(items) == ["Caneca artesanal"] and items[0]["price"] == 18.5 and "?" not in items[0]["url"]


@pytest.mark.parametrize("fn", [pa.parse_cheapshark, lambda d: pa.parse_steam(d, "PT"), lambda d: pa.parse_gog(d, "PT"),
                                lambda d: pa.parse_itunes(d, "PT"), lambda d: pa.parse_serpapi(d, "PT"), lambda d: pa.parse_serper(d, "PT"),
                                lambda d: pa.parse_googlebooks(d, "PT"), lambda d: pa.parse_etsy(d, "PT")])
def test_respostas_vazias_ou_estranhas_nao_rebentam(fn):
    for bad in ({}, {"items": None, "results": None, "products": None}, [], None, "erro", 5, [{"error": "x"}]):
        assert fn(bad) == []


@pytest.mark.parametrize("fn", [lambda d: oa.parse_ebay(d, "DE"), oa.parse_bestbuy])
def test_ebay_e_bestbuy_tambem_toleram_respostas_estranhas(fn):
    for bad in ({}, [], None, "erro", [{"errors": [1]}]):
        assert fn(bad) == []


def test_moeda_pela_etiqueta():
    assert [pa.currency_of(t) for t in ("€79,90", "$64.99", "£12.00", "R$ 99,90", "CHF 40", "sem símbolo")] == \
        ["EUR", "USD", "GBP", "BRL", "CHF", "EUR"]


# ---------- registo de lojas ----------
def _keys(monkeypatch, **kw):
    for k in ("ebay_client_id", "ebay_client_secret", "bestbuy_api_key", "serpapi_key", "serper_key", "google_books_api_key", "etsy_api_key"):
        monkeypatch.setattr(pa.settings, k, kw.get(k, ""))


def test_lojas_sem_chave_estao_sempre_ativas(monkeypatch):
    _keys(monkeypatch)
    s = pa.stores()
    assert set(s) == {"steam", "gog", "cheapshark", "itunes"} and all(c["official_api"] in pa.CALLS for c in s.values())
    assert s["cheapshark"]["region"] == "NON_EU" and "pt" in s["itunes"]["search_url"]


def test_lojas_com_chave_so_aparecem_com_a_chave(monkeypatch):
    _keys(monkeypatch, serpapi_key="k", etsy_api_key="e")
    s = pa.stores()
    assert {"google_shopping_serpapi", "etsy"} <= set(s) and "google_shopping_serper" not in s and "googlebooks" not in s
    assert s["google_shopping_serpapi"]["any_domain"] is True and s["google_shopping_serpapi"]["official_api"] == "serpapi"


# ---------- scraper com transporte falso ----------
@pytest.fixture
def fake(monkeypatch):
    _keys(monkeypatch, serpapi_key="K1", serper_key="K2", etsy_api_key="K3", google_books_api_key="K4")
    monkeypatch.setattr(oa, "get_cached", lambda k: None)
    monkeypatch.setattr(oa, "set_cached", lambda *a, **k: None)
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        u = str(req.url)
        table = {"storesearch": STEAM, "catalog.gog.com": GOG, "cheapshark.com/api": CHEAP, "itunes.apple.com": ITUNES,
                 "serpapi.com": SERPAPI, "google.serper.dev": SERPER, "googleapis.com/books": BOOKS, "etsy.com/v3": ETSY}
        for key, body in table.items():
            if key in u:
                return httpx.Response(200, json=body)
        return httpx.Response(404)
    OfficialApiScraper.transport = httpx.MockTransport(handler)
    yield seen
    OfficialApiScraper.transport = None


@pytest.mark.parametrize("store,expect", [("steam", ["ELDEN RING"]), ("gog", ["The Elder Scrolls III: Morrowind GOTY"]),
                                          ("cheapshark", ["ELDEN RING"]), ("itunes", ["Minecraft"]),
                                          ("google_shopping_serpapi", ["Samsung SSD 1TB 980", "Kingston NV2 1TB"]),
                                          ("google_shopping_serper", ["WD Blue SSD 1TB"]), ("googlebooks", ["Harry Potter: e a Pedra Filosofal"]),
                                          ("etsy", ["Caneca artesanal"])])
def test_cada_fornecedor_pesquisa_e_devolve_produtos_em_eur(fake, store, expect):
    items = OfficialApiScraper(store, official_stores()[store]).search("termo")
    assert [i.title for i in items] == expect and all(i.currency == "EUR" for i in items)


def test_chaves_e_parametros_vao_nos_pedidos(fake):
    OfficialApiScraper("google_shopping_serpapi", official_stores()["google_shopping_serpapi"]).search("ssd 1tb")
    OfficialApiScraper("google_shopping_serper", official_stores()["google_shopping_serper"]).search("ssd 1tb")
    OfficialApiScraper("etsy", official_stores()["etsy"]).search("caneca")
    by = {("serpapi" if "serpapi" in str(r.url) else "serper" if "serper" in str(r.url) else "etsy"): r for r in fake}
    assert by["serpapi"].url.params["api_key"] == "K1" and by["serpapi"].url.params["engine"] == "google_shopping" and by["serpapi"].url.params["gl"] == "pt"
    assert by["serper"].headers["X-API-KEY"] == "K2" and by["serper"].method == "POST"
    assert by["etsy"].headers["x-api-key"] == "K3"


def test_usd_do_google_shopping_e_convertido(fake):
    items = OfficialApiScraper("google_shopping_serpapi", official_stores()["google_shopping_serpapi"]).search("ssd")
    usd = items[1]
    assert usd.original_currency == "USD" and usd.original_price == 64.99 and usd.price != 64.99 and usd.seller_name == "Amazon.com"


# ---------- segurança: any_domain ----------
def _result(store, url):
    return ProductResult(store=store, external_id="1", title="Samsung SSD 1TB 980", url=url, price=50.0)


def test_google_shopping_aceita_links_de_varias_lojas_mas_exige_https(fake):
    ok, rej, _ = run_group3([_result("google_shopping_serpapi", "https://www.pcdiga.com/ssd"),
                             _result("google_shopping_serpapi", "http://www.outra-loja.com/ssd")], wanted_text="ssd 1tb")
    assert len(ok) == 1 and any("HTTPS" in r.reason or "http" in r.reason.lower() for r in rej)


def test_loja_normal_continua_a_exigir_o_dominio_certo(fake):
    ok, rej, _ = run_group3([_result("steam", "https://store.steampowered.com/app/1/"), _result("steam", "https://evil.example/app/1/")],
                            wanted_text="ssd 1tb")
    assert len(ok) == 1 and "não pertence" in rej[0].reason
