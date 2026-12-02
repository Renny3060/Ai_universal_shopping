# Configuração por loja. Seletores confirmados com scripts/inspect_store.py e analyze_html.py.
# search_url: faz a pesquisa no browser, copia o URL e troca o termo por {q}
# use_hint: se True, acrescenta ao termo a palavra da categoria (ex.: "placa grafica").
#           Testado: a Worten precisa dela; a PCDiga perde produtos com ela.
# free_shipping_over: preço a partir do qual o envio foi observado como grátis (0,00 €) no carrinho.
#           É uma observação, não a regra publicada da loja. Abaixo disto os portes ficam
#           desconhecidos (aviso), até haver mais observações.

STORES = {
    "pcdiga": {
        "search_url": "https://www.pcdiga.com/search?query={q}",
        "base_url": "https://www.pcdiga.com",
        "card": "div.product-list div.bg-background-off",
        "title": "h3",
        "price": ".price_special_price_wrapper p",
        "link": "a[href]",
        "image": "img",
        "country": "PT",
        "use_hint": False,
        "page_url": "https://www.pcdiga.com/search?query={q}&page={page}",
        "verticals": ["tech"],
        # observado no carrinho: grátis a 84,90 € (aspirador) e a 524,90 € (Asus RTX 5060).
        # A loja diz "consoante tipo e volume de encomenda": o limiar exato não é conhecido.
    },
    "worten": {
        "search_url": "https://www.worten.pt/search?query={q}",
        "base_url": "https://www.worten.pt",
        "card": "article.product-card",
        "wait": "article.product-card",
        "title_attr": "data-cnstrc-item-name",
        "price_attr": "data-cnstrc-item-price",
        "id_attr": "data-cnstrc-item-id",
        "link": "a[href^='/produtos/']",
        "image": "img.product-card__image",
        "country": "PT",
        "use_hint": True,
        "seller_label": "Vendido por",
        "own_seller_names": ["worten"],
        "page_url": "https://www.worten.pt/search?query={q}&page={page}",
        "verticals": ["tech"],
        # Sem valor de portes: dependem do vendedor. Observado (sem sessão iniciada):
        # Zotac RTX 5060 Solo, 464,41 €, vendida por LOJAWEB, envio estimado 6,90 €.
    },
    "olx": {
        "search_url": "https://www.olx.pt/ads/q-{q}/",
        "page_url": "https://www.olx.pt/ads/q-{q}/?page={page}",
        "base_url": "https://www.olx.pt",
        "q_sep": "-",
        "card": "div[data-testid='l-card']",
        "title": "h4",
        "price": "[data-testid='ad-price']",
        "link": "a[data-testid='card-title-link']",
        "image": "img",
        "id_attr": "id",
        "country": "PT",
        "use_hint": False,
        "default_condition": "used",
        "extra_domains": ["standvirtual.com"],
        "verticals": ["tech", "general", "cars", "moto"],
        "private_listings": True,
    },
    "aliexpress": {
        "page_url": "https://pt.aliexpress.com/w/wholesale-{q}.html?page={page}&g=y&SearchText={qp}",
        "search_url": "https://pt.aliexpress.com/w/wholesale-{q}.html",
        "base_url": "https://pt.aliexpress.com",
        "q_sep": "-",
        "card": "a.search-card-item",
        "title": "h3",
        "price": "div[aria-label$='€']",
        "image": "img.product-img",
        "id_regex": r"/item/(\d+)\.html",
        "url_strip_query": True,
        "rank_penalty": 25.0,   # hardware: marca/garantia UE incertas; retira pontos em best_value
        "use_hint": False,
        # Decisão (2026-12-02): loja fora da UE (a maioria dos artigos sai da China). O preço da listagem já traz IVA (IOSS)
        # até 150 €; soma-se só o direito fixo de 3 € por artigo da UE. Artigos expedidos de armazéns na UE ficam 3 € acima do real.
        "country": "CN",
        "region": "NON_EU",
        "vat_included": True,
        "verticals": ["tech", "general"],
    },
    "amazon_es": {
        "search_url": "https://www.amazon.es/s?k={q}",
        "page_url": "https://www.amazon.es/s?k={q}&page={page}",
        "base_url": "https://www.amazon.es",
        "card": "div[data-component-type='s-search-result']",
        "title": "h2",
        "price": "span.a-price > span.a-offscreen",
        "image": "img.s-image",
        "id_attr": "data-asin",
        "url_template": "https://www.amazon.es/dp/{id}",
        "country": "ES",
        "use_hint": False,
        "verticals": ["tech", "general"],
        "solo": True,   # só corre depois das outras lojas (em paralelo devolvia 0 itens)
    },
    "motocard": {
        "search_url": "https://www.motocard.com/pt/search?q={q}&p=1&nidx",
        "page_url": "https://www.motocard.com/pt/search?p={page}&order=relevance&q={q}&nidx",
        "base_url": "https://www.motocard.com",
        "verticals": ["moto"],
        "trust_search": True,
    },
    "standvirtual": {
        "search_url": "https://www.standvirtual.com/carros/q-{q}",
        "page_url": "https://www.standvirtual.com/carros/q-{q}?page={page}",
        "base_url": "https://www.standvirtual.com",
        "q_sep": "-",
        "card": "article[data-id]",
        "title": "h2",
        "price": "h3 span",
        "link": "h2 a",
        "image": "img",
        "id_attr": "data-id",
        "default_condition": "used",
        "wait": "article[data-id] h3 span",
        "extra_domains": ["standvirtual.com"],
        "verticals": ["cars"],
    },
    "mediamarkt": {
        "search_url": "https://www.mediamarkt.es/es/search.html?query={q}",
        "base_url": "https://www.mediamarkt.es",
        "country": "ES",
        "verticals": ["tech", "general"],
    },
    "globaldata": {
        "search_url": "https://www.globaldata.pt/search?q={q}&search-button=&lang=null",
        "base_url": "https://www.globaldata.pt",
        "card": "div.product[data-pid]",
        "title": "a[data-qa='product-tile-name-link']",
        "price": ".js-sales .js-unit-price",
        "link": "a[data-qa='product-tile-name-link']",
        "id_attr": "data-pid",
        "country": "PT",
        "verticals": ["tech"],
    },
        "assismatica": {
        "search_url": "https://www.assismatica.pt/pt/pesquisa?q={q}",
        "page_url": "https://www.assismatica.pt/pt/pesquisa?p={page}&q={qp}",
        "base_url": "https://www.assismatica.pt",
        "card": "li.product-item",
        "title": "h5.product-item__title a",
        "price": ".prodcut-price",
        "link": "h5.product-item__title a",
        "image": "img",
        "id_attr": None,
        "country": "PT",
        "verticals": ["tech"],
    },
    "mhr": {
        "search_url": "https://www.mhr.pt/p4-pesquisa-pt?token=&category=&pesquisa={q}",
        "base_url": "https://www.mhr.pt",
        "card": "div.cat_wrap div.prd_d",
        "title": "div.prd_title a",
        "price": "div.price",
        "link": "div.prd_title a",
        "image": "img",
        "id_attr": "id",
        "country": "PT",
        "verticals": ["tech"],
    },
    "imperiomultimedia": {
        "search_url": "https://imperiomultimedia.pt/?s={q}",
        "base_url": "https://imperiomultimedia.pt",
        "card": "div.e-loop-item.product",
        "title": "h1 a",
        "price": ".preco-atual .woocommerce-Price-amount",
        "link": "h1 a",
        "image": "img",
        "country": "PT",
        "verticals": ["tech"],
    },
    # ---- Informática: seletores confirmados no Chrome (2026-11-27), testados com ConfigurableScraper ----
    "chip7": {
        # Sem "card": os 24 resultados vêm em JSON-LD (schema.org). A pesquisa usa o parâmetro main_query.
        "search_url": "https://chip7.pt/?main_query={q}",
        "base_url": "https://chip7.pt",
        "delivers_pt": True,                      # loja portuguesa
        "country": "PT",
        "verticals": ["tech"],
    },
    "clickfiel": {
        "search_url": "https://www.clickfiel.pt/pesquisa?s={q}",
        "base_url": "https://www.clickfiel.pt",
        "delivers_pt": True,                      # loja portuguesa
        "card": "div.bloco-produto",
        "title": "div.title",
        "price": "div.price:not(.old)",          # em promoção há dois: .new (atual) e .old (riscado)
        "link": "a[href]",
        "image": "img",
        "country": "PT",
        "verticals": ["tech"],
    },
    "versus_gamers": {
        "search_url": "https://www.vsgamers.es/search?q={q}",
        "base_url": "https://www.vsgamers.es",
        "delivers_pt": None,                      # por confirmar: nenhuma página oficial menciona Portugal
        "card": "div.vs-product-card",
        "title": "div.vs-product-card-title",
        "title_extra": ["a.vs-product-card-detail-brand", "a.vs-product-card-detail-category"],   # o título só tem o modelo ("Alliance")
        "price": "span.vs-product-card-prices-price",
        "link": "a[href]",
        "image": "img",
        "country": "ES",
        "verticals": ["tech"],
    },
    "pccomponentes": {
        # Site português da PcComponentes (entrega em PT confirmada). Sem "card": a página traz um ItemList em JSON-LD.
        "search_url": "https://www.pccomponentes.pt/search/?query={q}",
        "base_url": "https://www.pccomponentes.pt",
        "delivers_pt": True,
        "country": "PT",
        "verticals": ["tech"],
    },
    "pcbox": {
        # Sem "card": o cartão tem só classes Tailwind genéricas (frágeis); a página traz os produtos em JSON-LD.
        "search_url": "https://www.pcbox.com/search?q={q}",
        "base_url": "https://www.pcbox.com",
        "delivers_pt": None,                      # por confirmar: o rodapé não tem página de envios com Portugal
        "country": "ES",
        "verticals": ["tech"],
    },
    "neobyte": {
        "search_url": "https://www.neobyte.es/buscador?s={q}",
        "base_url": "https://www.neobyte.es",
        "delivers_pt": None,                      # por confirmar: a página de envios não menciona Portugal
        "card": "article.product-miniature",
        "title": "h2.h3",
        "price": "span.product-price",
        "link": "a[href]",
        "image": "img",
        "country": "ES",
        "verticals": ["tech"],
    },
    # ---- Moto e calçado (WooCommerce): seletores testados offline e ao vivo (2026-12-02) ----
    "caparicapeles": {
        "search_url": "https://caparicapeles.pt/?s={q}&post_type=product&dgwt_wcas=1",
        "base_url": "https://caparicapeles.pt",
        "delivers_pt": True,                      # loja portuguesa
        "card": "li.product.type-product",
        "title": "h2.woocommerce-loop-product__title",
        "price": "span.price ins .woocommerce-Price-amount, span.price > .woocommerce-Price-amount",   # em promoção o preço atual está em <ins>
        "link": "a.woocommerce-LoopProduct-link",
        "image": "img",
        "country": "PT",
        "verticals": ["moto"],
    },
    "escapeshoes": {
        "search_url": "https://www.escapeshoes.com/?s={q}&post_type=product&lang=pt-pt",
        "base_url": "https://www.escapeshoes.com",
        "delivers_pt": True,
        "card": "div.product-small.box",
        "title": "p.product-title a",
        "price": "span.price ins .woocommerce-Price-amount, span.price > .woocommerce-Price-amount",
        "link": "p.product-title a",
        "image": "img",
        "country": "PT",
        "verticals": ["general"],
    },
}


import json as _json
from backend.config import BASE_DIR as _BASE_DIR, DATA_DIR as _DATA_DIR


def _load_auto_stores(filename: str = "stores_auto.json", directory=None) -> None:
    """Junta ao registo as lojas de <directory>/<filename> (por defeito data/; nunca substitui uma que já exista)."""
    path = (directory or _DATA_DIR) / filename
    if not path.exists():
        return
    try:
        data = _json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for key, cfg in data.items():
        if key not in STORES and isinstance(cfg, dict) and not cfg.get("disabled"):
            STORES[key] = cfg


_load_auto_stores()
try:                                      # lojas de APIs oficiais: só existem se houver chave no .env
    from backend.agents.group2_search.official_apis import official_stores as _official_stores
    for _k, _cfg in _official_stores().items():
        STORES.setdefault(_k, _cfg)
except Exception:                         # noqa: BLE001 - uma API mal configurada nunca impede o arranque
    pass
_load_auto_stores("stores_probed.json")     # lojas ativadas pelo sondador (scripts.activate_catalog)
_load_auto_stores("stores_probed.json", _BASE_DIR / "catalog")   # semente versionada: um servidor novo arranca já com estas lojas

# Tipo de loja (não vem do registo automático, que pode ser regenerado).
_STORE_KINDS = {"bertrand": "books", "almedina": "books"}
for _k, _kind in _STORE_KINDS.items():
    if _k in STORES:
        STORES[_k]["kind"] = _kind


# Pedidos de remoção: lojas desligadas por configuração (DISABLED_STORES) saem de todas as pesquisas, em qualquer origem do registo.
from backend.config import settings as _settings
for _k in _settings.disabled_store_set:
    STORES.pop(_k, None)
