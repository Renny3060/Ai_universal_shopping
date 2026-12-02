import re
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Callable, Optional

from loguru import logger

from backend.agents.group2_search.configurable_scraper import ConfigurableScraper
from backend.agents.group2_search.stores import STORES
from backend.config import settings
from backend.schemas.product import ProductResult
from backend.services import store_health
from backend.services.robots import RobotsDisallowed
from backend.services.regions import country_region, store_region, stores_in_regions
from backend.services.price_tracker import save_results
from backend.utils.term_match import is_category_word, number_in, query_terms, title_tokens, word_in

# Sufixos que mudam o modelo (5060 Ti, 7600 XT, 4070 Super...)
_SUFFIX = r"(ti|super|xtx|xt)\b"

# Capacidades (16gb, 1tb): quem as valida é o validador (spec_check), não este filtro
_CAPACITY_TOKEN = re.compile(r"^\d+(gb|tb|go)$")

_STOPWORDS = {"de", "da", "do", "das", "dos", "para", "com", "the", "and", "por", "um", "uma"}


def _fold(text: str) -> str:
    """Minúsculas e sem acentos."""
    nfd = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn")

# Loja que respondeu sem produtos (bloqueios levantam exceção e ficam como erro real).
NO_RESULTS = "Sem resultados nesta loja para este termo."
ROBOTS_MSG = "A loja não permite pesquisa automática (robots.txt): usa a ligação direta."

# Orçamento de tempo do scraping (segundos). As lojas que não terminarem a tempo são largadas e
# continuam a carregar em segundo plano, por isso ficam na cache para a pesquisa seguinte.
SCRAPE_BUDGET_S = 210.0   # 3,5 min; com os 270 s do LLM (category_llm) a pesquisa fica sempre abaixo dos 10 min
MAX_WORKERS = 8           # a via HTTP é leve; os browsers continuam limitados a MAX_BROWSERS (browser.py)
MAX_STORES = 30           # lojas por pesquisa quando há centenas ativas (as de melhor prioridade)
TIMEOUT_MSG = "Tempo esgotado: a loja demorou demasiado (continua a carregar para a cache)."
NOT_REACHED_MSG = "Não chegou a ser pesquisada (tempo esgotado)."
EMPTY_SUSPECT = "Possível bloqueio: a loja não devolveu produtos (página vazia)."

def _words_ok(title: str, query: str, categories_optional: bool = False) -> bool:
    """Cada palavra significativa do pedido tem de estar no título como PALAVRA INTEIRA (ou um sinónimo noutra
    língua; plural simples tolerado). Palavras descritivas (novo, barato, polegadas...) não contam.
    categories_optional: com um número de modelo no pedido, palavras de categoria ("placa gráfica") podem faltar."""
    tokens = title_tokens(title)
    for w in query_terms(query):
        if categories_optional and is_category_word(w):
            continue
        if not word_in(w, tokens):
            return False
    return True

# Palavras de 2 letras que NÃO são modelos (unidades, siglas comuns, sufixos tratados à parte).
_SHORT_SKIP = {"ti", "xt", "pc", "tv", "hd", "gb", "tb", "go", "mb", "hz", "kg", "cm", "mm", "ml",
               "em", "ou", "no", "na", "os", "as", "ao", "se", "el", "la", "le", "un", "en", "et"}


def _short_ok(title: str, query: str) -> bool:
    """Siglas de modelo de 2 letras (ex.: 'tt' em 'audi tt', 'cx' em 'mazda cx') têm de aparecer
    no título como palavra inteira. Só conta quando o termo tem 2 ou mais palavras, para
    'audi tt' não devolver A3, A4 ou Q7."""
    words = [w for w in re.findall(r"[a-z]+", _fold(query)) if w not in _STOPWORDS]
    if len(words) < 2:
        return True
    t = _fold(title)
    for w in words:
        if len(w) == 2 and w not in _SHORT_SKIP:
            if not re.search(rf"(?<![a-z0-9]){w}(?![a-z0-9])", t):
                return False
    return True


def _any_word_ok(title: str, query: str) -> bool:
    """Pelo menos uma palavra significativa do termo no título (palavra inteira, plural/sinónimo tolerados).
    Termos sem palavras significativas não filtram nada."""
    words = query_terms(query)
    if not words:
        return True
    tokens = title_tokens(title)
    return any(word_in(w, tokens) for w in words)


def _model_in(token: str, title: str) -> bool:
    """Número de modelo no título: "5060" não casa com "50600"; "5060ti" casa com "5060 Ti"."""
    if number_in(token, title):
        return True
    return any(c.isalpha() for c in token) and token in re.sub(r"[\s-]+", "", _fold(title))

def relevant(title: str, keywords: str, trust_words: bool = False) -> bool:
    """Os números de modelo da pesquisa (ex.: 5060, 4060) têm de aparecer no título.
    Capacidades como 16gb ou 1tb são ignoradas aqui (o validador trata delas).
    Se o termo tem sufixo (Ti, Super, XT), o título tem de ter o mesmo sufixo;
    se não tem, o título não pode ter nenhum (5060 não aceita 5060 Ti).
    trust_words=True (loja com trust_search): a pesquisa da própria loja já filtra por
    palavras, por isso não se exige cada palavra no título (só os números de modelo)."""
    q = keywords.lower()
    t = title.lower()
    tokens = re.findall(r"[a-z0-9]+", q)
    must = [
        m for m in tokens
        if any(c.isdigit() for c in m) and not _CAPACITY_TOKEN.match(m)
    ]

    for m in must:
        if not _model_in(m, title):
            return False
        q_suffix = re.search(rf"{re.escape(m)}\s*{_SUFFIX}", q)
        t_suffix = re.search(rf"{re.escape(m)}\s*{_SUFFIX}", t)
        if q_suffix:
            if not t_suffix or t_suffix.group(1) != q_suffix.group(1):
                return False
        elif t_suffix:
            return False
    has_digits = any(any(c.isdigit() for c in m) for m in tokens)
    if trust_words:
        return True if has_digits else _any_word_ok(title, keywords)
    # Com um número de modelo a sério (5060, 16gb, x5) as palavras de categoria podem faltar ("placa gráfica
    # rtx 5060" aceita "MSI GeForce RTX 5060"), mas as outras continuam exigidas ("iphone 15 pro" exige "pro").
    has_model = any(any(c.isdigit() for c in m) and len(m) >= 3 for m in tokens)
    if not _words_ok(title, keywords, categories_optional=has_model):
        return False
    # Com só números soltos (ex.: 'audi tt 2.0') as siglas de 2 letras também contam.
    return True if has_model else _short_ok(title, keywords)


_SOFT_TOKEN = re.compile(
    r"^(\d+[.,]?\d*(gb|tb|mb|hz|w|mah|pol|polegadas?|k)|\"|gaming|gamer|novo|nova|usado|recondicionado|"
    r"preto|branco|cinza|cinzento|azul|vermelho)$")
_MODEL_TOKEN = re.compile(r"^(rtx|gtx|rx|gt|arc|\d{3,5}[a-z]{0,2})$")


def relax_terms(keywords: str) -> list[str]:
    """Termos mais curtos, do menos para o mais agressivo, para recuar quando a pesquisa interna de uma loja
    não acha nada com o termo completo. 1.º: tira RAM/SSD/Hz, cores, estado e 'gaming' (máx. 4 palavras);
    2.º: tira também GPU e números de modelo (máx. 3). Os requisitos continuam a ser aplicados depois, nos
    filtros. Lista vazia se não houver nada a simplificar."""
    tokens = keywords.split()
    soft = [t for t in tokens if not _SOFT_TOKEN.match(_fold(t))]
    hard = [t for t in soft if not _MODEL_TOKEN.match(_fold(t))]
    out: list[str] = []
    for cand in (soft[:4], hard[:3]):
        term = " ".join(cand)
        if cand and term != keywords and term not in out and len(hard) >= 2:
            out.append(term)
    return out


def search_all(
    keywords: str,
    stores: Optional[list[str]] = None,
    excluded: Optional[list[str]] = None,
    save: bool = True,
    use_cache: bool = True,
    hint: Optional[str] = None,
    max_pages: Optional[int] = None,
    vertical: Optional[str] = None,
    time_budget: Optional[float] = SCRAPE_BUDGET_S,
    regions: Optional[list[str]] = None,
    max_stores: Optional[int] = MAX_STORES,
    home_country: Optional[str] = None,
    on_progress: Optional[Callable[[str, int, Optional[str], int, int], None]] = None,
    on_items: Optional[Callable[[str, list[ProductResult]], None]] = None,
) -> tuple[list[ProductResult], dict[str, str]]:
    """Pesquisa em todas as lojas em paralelo. Devolve (resultados por preço, erros por loja).

    hint: palavra da categoria (ex.: 'placa grafica'), acrescentada ao termo só nas
    lojas com use_hint=True em stores.py.
    max_pages: páginas por loja (por defeito, MAX_PAGES do .env). Só conta nas lojas
    com page_url em stores.py.
    time_budget: segundos máximos de espera pelas lojas (None = sem limite). As lojas mais
    fiáveis arrancam primeiro; as que não terminarem a tempo aparecem como erro e ficam a
    carregar em segundo plano (os resultados entram na cache para a próxima pesquisa).
    regions: só pesquisa lojas destas regiões (PT, EU, US, WORLD); vazio/None = todas.
    max_stores: com centenas de lojas ativas, pesquisa só as N de melhor prioridade (saúde, resultados
    recentes) dentro da região/vertical pedidas, repartidas por região (select_diverse; home_country = país do
    utilizador, que fica com a maior fatia); None = sem limite. Ignorado com `stores` explícito.
    on_progress(loja, nº de produtos, erro ou None, lojas concluídas, total): chamada a cada loja que termina,
    para a interface mostrar o avanço (exceções da chamada são ignoradas).
    on_items(loja, artigos): chamada a cada loja que termina com os artigos dela que passam no filtro de relevância
    (sem LLM), para a interface mostrar resultados provisórios enquanto as outras lojas ainda correm (streaming)."""
    names = [s for s in (stores or list(STORES)) if s not in (excluded or [])]
    if regions:
        in_region = set(stores_in_regions(STORES, regions))
        names = [s for s in names if s in in_region]
    if vertical:
        names = [s for s in names if vertical in STORES[s].get("verticals", [])]
    if not stores:  # com lojas pedidas explicitamente (diagnóstico) não se salta nenhuma
        names = [n for n in names if not store_health.is_disabled(n)]
    names.sort(key=lambda n: -store_health.priority(n))   # estável: empate mantém a ordem
    if not stores and max_stores and len(names) > max_stores:
        names = select_diverse(names, max_stores, home_country)
    pages = max_pages or settings.max_pages
    finished = [0]
    total = len(names)

    def notify(name: str, n_items: int, error: Optional[str]) -> None:
        finished[0] += 1
        if on_progress:
            try:
                on_progress(name, n_items, error, finished[0], total)
            except Exception:                                 # noqa: BLE001 - a interface nunca pára a pesquisa
                pass
    results: list[ProductResult] = []
    errors: dict[str, str] = {}

    if not names:
        errors["_config"] = "Todas as lojas estão excluídas (ver 'Lojas a excluir' / perfil)."
        return results, errors

    def run(name: str) -> list[ProductResult]:
        cfg = STORES[name]
        term = f"{hint} {keywords}".strip() if hint and cfg.get("use_hint") else keywords
        if cfg.get("official_api"):                # API oficial (eBay, Best Buy): sem HTML nem browser
            from backend.agents.group2_search.official_apis import OfficialApiScraper
            return OfficialApiScraper(name, cfg).search(term, use_cache=use_cache, max_pages=pages)
        items = ConfigurableScraper(name, cfg).search(term, use_cache=use_cache, max_pages=pages)
        for short in relax_terms(term):            # termo demasiado específico para a pesquisa interna da loja
            if items:
                break
            logger.info("{} sem resultados com {!r}; a recuar para {!r}", name, term, short)
            items = ConfigurableScraper(name, cfg).search(short, use_cache=use_cache, max_pages=pages)
        return items

    deadline = None if time_budget is None else time.monotonic() + time_budget

    def phase(batch: list[str], workers: int) -> bool:
        """Corre as lojas de `batch` com `workers` threads, até ao prazo comum.
        Devolve True se o prazo esgotou antes de todas terminarem."""
        pool = ThreadPoolExecutor(max_workers=max(1, min(workers, len(batch))))
        futures = {pool.submit(run, n): n for n in batch}
        pending = set(futures)
        try:
            while pending:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise FuturesTimeout()
                done, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
                if not done:
                    raise FuturesTimeout()
                for fut in done:
                    name = futures[fut]
                    try:
                        items = fut.result()
                    except Exception as e:  # uma loja a falhar não pode parar as outras
                        if isinstance(e, RobotsDisallowed):          # decisão da loja, não avaria: não conta para a desativar
                            errors[name] = ROBOTS_MSG
                            notify(name, 0, errors[name])
                            continue
                        errors[name] = f"{type(e).__name__}: {e}"
                        store_health.record(name, 0, error=True, detail=errors[name])
                        notify(name, 0, errors[name])
                        continue
                    store_health.record(name, len(items))
                    if not items:
                        # Loja "solo" (sensível a pedidos simultâneos): vazio após as tentativas
                        # é suspeito, não é "sem resultados".
                        errors[name] = EMPTY_SUSPECT if STORES[name].get("solo") else NO_RESULTS
                    results.extend(items)
                    if on_items and items:
                        trust = STORES.get(name, {}).get("trust_search", False)
                        try:
                            on_items(name, [r for r in items if relevant(r.title, keywords, trust)])
                        except Exception:                         # noqa: BLE001 - a interface nunca pára a pesquisa
                            pass
                    notify(name, len(items), errors.get(name))
            return False
        except FuturesTimeout:
            for fut in pending:
                name = futures[fut]
                if fut.cancel():            # ainda nem tinha arrancado: não é culpa da loja
                    errors[name] = NOT_REACHED_MSG
                else:                       # estava a correr e foi demasiado lenta
                    errors[name] = TIMEOUT_MSG
                    store_health.record(name, 0, error=True, detail="tempo esgotado")
            return True
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    # Lojas "solo" (ex.: Amazon.es devolve páginas vazias quando corre ao mesmo tempo que as
    # outras) só arrancam depois das restantes terminarem, uma de cada vez.
    solo_names = [n for n in names if STORES[n].get("solo")]
    par_names = [n for n in names if n not in solo_names]
    timed_out = phase(par_names, MAX_WORKERS) if par_names else False
    if solo_names:
        if timed_out:
            for n in solo_names:
                errors[n] = NOT_REACHED_MSG
        else:
            phase(solo_names, 1)

    results = [
        r for r in results
        if relevant(r.title, keywords, STORES.get(r.store, {}).get("trust_search", False))
    ]
    results.sort(key=lambda r: r.price)

    if save and results:
        save_results(results)
    return results, errors


HOME_SHARE = 0.4          # fatia das lojas escolhidas que vem da região do utilizador (se houver)


def select_diverse(names: list[str], limit: int, home_country: Optional[str] = None,
                   cfgs: Optional[dict] = None) -> list[str]:
    """Escolhe até `limit` lojas de `names` (já por ordem de prioridade) repartindo por região (PT, EU, US, WORLD).
    A região do utilizador fica com HOME_SHARE do total; o resto reparte-se à vez pelas restantes regiões.
    Dentro de cada região mantém-se a ordem de prioridade. Sem `home_country`, reparte por igual."""
    cfgs = STORES if cfgs is None else cfgs
    if len(names) <= limit:
        return list(names)
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(store_region(cfgs.get(n, {})), []).append(n)
    home = country_region(home_country) if home_country else None
    picked: list[str] = []
    if home in groups:
        take = max(1, round(limit * HOME_SHARE))
        picked += groups[home][:take]
        groups[home] = groups[home][take:]
    others = [r for r in groups if r != home]
    for order in (others, list(groups)):        # 1.º as outras regiões à vez; se esgotarem, completa com qualquer uma
        while len(picked) < limit and any(groups[r] for r in order):
            for r in order:
                if groups[r] and len(picked) < limit:
                    picked.append(groups[r].pop(0))
    return picked


def direct_search_url(store: str, keywords: str) -> str | None:
    """Ligação direta à pesquisa da loja no site dela (para lojas que não deu para ler automaticamente)."""
    cfg = STORES.get(store)
    if not cfg or not cfg.get("search_url"):
        return None
    try:
        return ConfigurableScraper(store, cfg).build_url(keywords)
    except (KeyError, ValueError, IndexError):
        return None
