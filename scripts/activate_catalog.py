"""Ativa lojas do catálogo em massa, sem configuração manual: sonda cada domínio (probe_site).

Fase 1 (HTTP, rápida, em paralelo): lojas que servem a pesquisa a clientes sem browser.
Fase 2 (--browser): lojas que abrem mas cuja pesquisa só aparece com JavaScript (nunca as bloqueadas).

Escreve:
  data/stores_probed.json   lojas ativas (entram em STORES no arranque)
  data/catalog_status.json  resultado de TODAS as lojas testadas (estado, via, motivo), para retomar e analisar

Uso:
  python -m scripts.activate_catalog                        # fase 1 em todas as candidatas novas
  python -m scripts.activate_catalog --browser              # + fase 2 nas bloqueadas/sem pesquisa
  python -m scripts.activate_catalog --only newegg --force  # uma loja, repetindo
  python -m scripts.activate_catalog --limit 40 --workers 12
  python -m scripts.activate_catalog --retry bloqueada,sem_pesquisa --apis-only   # só conectores de plataforma
"""
import csv
import json
import os
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from rich.console import Console

from backend.agents.group2_search.auto_selectors import store_slug
from backend.agents.group2_search.batch_discovery import count_by_region, drop_known, host_of, known_hosts_from_stores, read_candidates
from backend.agents.group2_search.browser import fetch_html
from backend.agents.group2_search.probe import ACTIVE, BLOCKED, NO_SEARCH, ProbeResult, probe_site
from backend.agents.group2_search.stores import STORES
from backend.config import DATA_DIR

console = Console()
PROBED = DATA_DIR / "stores_probed.json"
STATUS = DATA_DIR / "catalog_status.json"
DEFAULT_SOURCES = [DATA_DIR / "lojas_candidatas.csv", DATA_DIR / "lojas_candidatas_extra.csv"]
_lock = threading.Lock()


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")          # escrita atómica: um Ctrl+C a meio não deixa o JSON truncado
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def unique_key(name: str, country: str, taken: set[str]) -> str:
    key = store_slug(name) or "loja"
    if key in taken:
        key = f"{key}_{country.lower()}"
    n = 2
    while key in taken:
        key, n = f"{store_slug(name)}_{country.lower()}_{n}", n + 1
    return key


def record(res: ProbeResult, row: dict, status: dict, probed: dict) -> None:
    host = host_of(res.base_url)
    with _lock:
        status[host] = {"name": res.name, "country": row.get("pais", ""), "category": row.get("categoria", ""),
                        "state": res.state, "mode": res.mode, "how": res.how, "n": res.n_products,
                        "detail": res.detail[:160], "at": time.strftime("%Y-%m-%d %H:%M")}
        if res.state == ACTIVE:
            key = unique_key(res.name, row.get("pais", ""), set(STORES) | set(probed))
            probed[key] = res.cfg
        _write_json(STATUS, status)
        _write_json(PROBED, probed)


def load_candidates(paths: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for p in paths:
        if p.exists():
            rows += read_candidates(p)
    return drop_known(rows, known_hosts_from_stores(STORES))


def load_all_candidates(paths: list[Path]) -> list[dict]:
    """Todas as candidatas dos CSV (sem tirar as que já estão em STORES), sem repetir domínios."""
    seen: set[str] = set()
    out: list[dict] = []
    for p in paths:
        if p.exists():
            for r in read_candidates(p):
                h = host_of(r["url_inicial"])
                if h not in seen:
                    seen.add(h)
                    out.append(r)
    return out


def run_phase(rows: list[dict], workers: int, browser: bool, status: dict, probed: dict,
              apis_only: bool = False) -> Counter:
    counts: Counter = Counter()
    if not rows:
        return counts

    def work(row: dict) -> tuple[dict, ProbeResult]:
        res = probe_site(row["nome"], row["url_inicial"], row.get("pais", "PT"), row.get("categoria", "Eletrónica"),
                         browser_fetch=(lambda u: fetch_html(u, timeout_ms=25000)) if browser else None,
                         apis_only=apis_only)
        return row, res

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, r) for r in rows]
        for fut in as_completed(futures):
            try:
                row, res = fut.result()
            except Exception as e:                      # uma loja a falhar não pára as outras
                console.print(f"[red]erro inesperado: {type(e).__name__}: {e}[/red]")
                continue
            record(res, row, status, probed)
            counts[res.state] += 1
            done += 1
            color = "green" if res.state == ACTIVE else "yellow" if res.state in (BLOCKED, NO_SEARCH) else "red"
            console.print(f"[{done}/{len(rows)}] {res.name}: [{color}]{res.state}[/{color}] "
                          f"{res.mode or ''} {res.how} {res.detail[:60]}")
    return counts


def main() -> int:
    args = sys.argv[1:]

    def opt(name: str, default=None):
        return args[args.index(name) + 1] if name in args else default

    workers = int(opt("--workers", 16))
    limit = int(opt("--limit", 0)) or None
    only = (opt("--only") or "").lower()
    force = "--force" in args
    sources = [Path(a) for a in args if a.endswith(".csv")] or DEFAULT_SOURCES

    rows = load_candidates(sources)
    status, probed = _read_json(STATUS), _read_json(PROBED)
    if only:
        rows = [r for r in rows if only in r["nome"].lower() or only in r["url_inicial"].lower()]
    retry_states = set((opt("--retry") or "").split(",")) - {""}
    if retry_states:
        # repete as lojas que falharam com estes estados (ex.: --retry bloqueada,sem_pesquisa) com os métodos novos
        rows = load_all_candidates(sources)
        rows = [r for r in rows if status.get(host_of(r["url_inicial"]), {}).get("state") in retry_states]
    elif not force:
        rows = [r for r in rows if host_of(r["url_inicial"]) not in status]
    if limit:
        rows = rows[:limit]

    console.print(f"{len(rows)} lojas a testar (HTTP, {workers} em paralelo). Candidatas: {count_by_region(rows)}")
    t0 = time.time()
    c1 = run_phase(rows, workers, False, status, probed, apis_only="--apis-only" in args)
    console.print(f"\nFase 1 em {time.time() - t0:.0f}s:", dict(c1))

    if "--browser" in args:
        # Só as lojas que ABRIRAM mas cuja pesquisa é desenhada por JavaScript (sem_pesquisa). As bloqueadas (403/429,
        # Cloudflare...) ficam de fora de propósito: abrir-lhes um browser seria contornar a recusa da loja.
        retry = [r for r in rows if status.get(host_of(r["url_inicial"]), {}).get("state") == NO_SEARCH]
        console.print(f"\nFase 2 (browser): {len(retry)} lojas, {min(4, workers)} em paralelo.")
        t1 = time.time()
        c2 = run_phase(retry, min(4, workers), True, status, probed)
        console.print(f"Fase 2 em {time.time() - t1:.0f}s:", dict(c2))

    total = Counter(v["state"] for v in status.values())
    console.print("\nTotal testadas:", dict(total))
    by_region = Counter()
    from backend.services.regions import country_region
    for key, cfg in probed.items():
        by_region[country_region(cfg.get("country"))] += 1
    console.print("Lojas ativas ativadas por região:", dict(by_region), "| em STORES:", len(STORES) + len(probed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
