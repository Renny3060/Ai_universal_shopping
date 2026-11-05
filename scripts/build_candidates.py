"""Junta catalog/*.txt com as candidatas que já existem e escreve data/lojas_candidatas_extra.csv.

Só inclui lojas novas: tira as que já estão em STORES, em data/lojas_candidatas.csv ou repetidas.
Uso:  python -m scripts.build_candidates
Depois:  python -m scripts.discover_batch data/lojas_candidatas_extra.csv --resume"""
import csv
import sys

from backend.agents.group2_search.batch_discovery import (
    CANDIDATE_FIELDS, CATALOG_CATEGORIES, count_by_region, drop_known, host_of, known_hosts_from_stores,
    parse_catalog, read_candidates,
)
from backend.agents.group2_search.stores import STORES
from backend.config import BASE_DIR, DATA_DIR

SOURCES = sorted((BASE_DIR / "catalog").glob("*.txt"))      # todas as listas do catálogo
EXISTING = DATA_DIR / "lojas_candidatas.csv"
OUT = DATA_DIR / "lojas_candidatas_extra.csv"


def main() -> int:
    rows, errors = [], []
    for src in SOURCES:
        r, e = parse_catalog(src.read_text(encoding="utf-8"))
        rows += r
        errors += [f"{src.name}: {x}" for x in e]
    for e in errors:
        print("ERRO", e, file=sys.stderr)

    from backend.agents.group2_search.top_sites import load_top_sites
    for s in load_top_sites():                      # as maiores lojas entram também no teste automático (HTTP/API)
        rows.append({"nome": s.name, "url_inicial": f"https://{s.domain}/", "pais": s.country,
                     "categoria": "Eletrónica" if s.cat == "ge" else CATALOG_CATEGORIES.get(s.cat, "Eletrónica"),
                     "tipo": "loja", "risco_bloqueio": "desconhecido", "confianca": "nao_verificada"})

    known = known_hosts_from_stores(STORES)
    existing = read_candidates(EXISTING) if EXISTING.exists() else []
    known |= {host_of(r["url_inicial"]) for r in existing}
    new = drop_known(rows, known)

    with open(OUT, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CANDIDATE_FIELDS)
        w.writeheader()
        w.writerows(new)

    print(f"Catálogo: {len(rows)} lojas lidas, {len(new)} novas -> {OUT}")
    total = [*existing, *new]
    print("Candidatas por região (já existentes + novas):", count_by_region(total))
    print("Em STORES (a funcionar):", len(STORES))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
