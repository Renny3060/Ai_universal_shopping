"""Montagem de um PC completo: pesquisa cada peça, verifica a compatibilidade entre elas e escolhe a combinação
compatível mais barata.

As regras de compatibilidade vêm do título dos artigos (socket, DDR, fator de forma, potência). Quando o título não
diz, o facto fica desconhecido: não se rejeita a peça, mas aparece um aviso a dizer que não foi possível confirmar."""
import itertools
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional

from backend.agents.group1_input.compatibility_agent import (
    SOCKET_RAM, check_compatibility, detect_board_socket, detect_cpu_socket, detect_ram_type, gpu_min_psu,
)
from backend.schemas.ranking import RankedProduct

SLOTS = ["cpu", "motherboard", "ram", "gpu", "ssd", "psu", "case", "cooler"]
SLOT_LABELS = {"cpu": "Processador", "motherboard": "Placa-mãe", "ram": "Memória RAM", "gpu": "Placa gráfica",
               "ssd": "SSD", "psu": "Fonte de alimentação", "case": "Caixa", "cooler": "Cooler do processador"}
SLOT_EXAMPLES = {"cpu": "Ryzen 5 7600", "motherboard": "B650", "ram": "32GB DDR5", "gpu": "RTX 4060", "ssd": "1TB NVMe",
                 "psu": "650W", "case": "ATX", "cooler": "AM5"}
OPTIONAL_SLOTS = {"cooler"}
TOP_K = 4                          # opções por peça que entram na combinação (4^8 combinações no máximo)

# Palavra da categoria a juntar ao que o utilizador escreveu, quando ele não a escreveu.
_SLOT_WORDS = {
    "cpu": ("processador", r"processador|processor|\bcpu\b"),
    "motherboard": ("placa-mãe", r"placa[- ]m[ãa]e|motherboard"),
    "ram": ("memória ram", r"mem[óo]ria|\bram\b"),
    "ssd": ("ssd", r"\bssd\b|disco"),
    "psu": ("fonte de alimentação", r"fonte"),
    "case": ("caixa pc", r"caixa|torre|case|gabinete|chassis"),
    "cooler": ("cooler processador", r"cooler|dissipador|refriger|\baio\b|water"),
}
# O título tem de parecer a peça (positivo) e não pode parecer outra coisa (negativo). Sem isto, uma pesquisa de
# «Ryzen 5 7600» devolvia o primeiro artigo qualquer que uma loja generalista casasse por acaso.
_NOT_A_PART = r"port[áa]til|laptop|notebook|computador|\bpc\s+(?:gaming|gamer|completo|de\s+secretária)|mini\s?pc|all[- ]in[- ]one"
_TITLE_MUST = {
    "cpu": r"ryzen|core\s*(?:i[3579]|ultra)|\bi[3579][- ]\d{4,5}|athlon|pentium|celeron|xeon|processador|processor",
    "motherboard": r"placa[- ]m[ãa]e|motherboard|mainboard|placa\s+base|\b(?:[abhxzw])\d{3}[a-z]?\b",
    "ram": r"ddr[345]",
    "gpu": r"\b(?:rtx|gtx)\s?\d{3,4}|\brx\s?\d{3,4}|radeon|geforce|\barc\s?[ab]\d{3}|placa\s+gr[áa]fica|graphics\s+card|tarjeta\s+gr[áa]fica",
    "ssd": r"\bssd\b|nvme|\bm\.?2\b",
    "psu": r"fonte|power\s+supply|\bpsu\b|alimenta[çc][ãa]o",
    "case": r"caixa|torre|\bcase\b|gabinete|chassis|tower",
    "cooler": r"cooler|dissipador|refriger|\baio\b|water|ventoinha\s+cpu",
}
_TITLE_REJECT = {
    "cpu": _NOT_A_PART + r"|placa[- ]m[ãa]e|motherboard|\bcombo\b|\bbundle\b|\bkit\b|cooler|dissipador|ventoinha|suporte|gr[áa]fica|ssd|interruptor|cabo",
    "motherboard": _NOT_A_PART + r"|gr[áa]fica|cooler|suporte|bateria|cabo|\bkit\b|\bcombo\b|\bbundle\b|mem[óo]ria",
    "ram": _NOT_A_PART + r"|so-?dimm|sodimm|ssd|placa[- ]m[ãa]e|motherboard|gr[áa]fica|\bhdd\b|cart[ãa]o",
    "gpu": _NOT_A_PART + r"|suporte|cabo|riser|waterblock|backplate|dissipador|ventoinha|\bsli\b|adaptador",
    "ssd": _NOT_A_PART + r"|externo|external|portable|port[áa]til|enclosure|caixa\s+(?:para|externa)|adaptador|\bdock\b|cabo|\bhdd\b|cart[ãa]o",
    "psu": _NOT_A_PART + r"|carregador|power\s?bank|esta[çc][ãa]o|\busb\b|adaptador|cabo|transformador|inversor",
    "case": _NOT_A_PART + r"|ventoinha|\bfan\b|cabo|filtro|suporte\s+gpu|fonte|disco|\bhdd\b|\bssd\b",
    "cooler": _NOT_A_PART + r"|pasta\s+t[ée]rmica\s*$|gr[áa]fica|\bgpu\b",
}


@dataclass
class Candidate:
    slot: str
    title: str
    store: str
    url: str
    price: float
    total: float                       # preço + portes + impostos
    in_stock: bool = True
    image: Optional[str] = None
    facts: dict = field(default_factory=dict)
    condition: str = "new"


@dataclass
class Build:
    selection: dict[str, Candidate]
    total: float
    issues: list[str]
    warnings: list[str]
    within_budget: Optional[bool] = None       # None = sem orçamento

    @property
    def compatible(self) -> bool:
        return not self.issues


# ---------- Factos a partir do título ----------
_FORM_ORDER = ["ITX", "mATX", "ATX", "EATX"]           # do mais pequeno para o maior


def _form_tokens(text: str) -> set[str]:
    """Fatores de forma citados no texto. Tira cada um antes de procurar o seguinte: «micro-ATX» não conta como ATX."""
    t = text.lower()
    found: set[str] = set()
    for name, pattern in (("EATX", r"e-?atx"), ("ITX", r"mini[- ]?itx|\bm-?itx\b|\bitx\b"),
                          ("mATX", r"micro[- ]?atx|\bm-?atx\b|\bmatx\b"), ("ATX", r"\batx\b")):
        if re.search(pattern, t):
            found.add(name)
            t = re.sub(pattern, " ", t)
    return found


def _largest(forms: set[str]) -> Optional[str]:
    return max(forms, key=_FORM_ORDER.index) if forms else None


def _form_factor(text: str) -> Optional[str]:
    """Fator de forma de uma placa-mãe (o maior citado no título)."""
    return _largest(_form_tokens(text))


def _case_forms(text: str) -> Optional[set[str]]:
    """Fatores de forma de placa que a caixa aceita (a maior que cita aceita também as mais pequenas); None se não diz."""
    largest = _largest(_form_tokens(text))
    if largest is None and re.search(r"mid[- ]?tower|full[- ]?tower|torre\s+(?:m[ée]dia|completa)", text.lower()):
        largest = "ATX"
    return set(_FORM_ORDER[: _FORM_ORDER.index(largest) + 1]) if largest else None


def _ram_gb(text: str) -> Optional[int]:
    t = text.lower()
    kit = re.search(r"(\d+)\s*x\s*(\d+)\s*gb", t)
    if kit:
        return int(kit.group(1)) * int(kit.group(2))
    m = re.search(r"(\d{1,3})\s*gb", t)
    return int(m.group(1)) if m else None


def _psu_watts(text: str) -> Optional[int]:
    m = re.search(r"(?<![\d.,])(\d{3,4})\s?w\b", text.lower())
    return int(m.group(1)) if m else None


def _cooler_sockets(text: str) -> Optional[set[str]]:
    t = text.lower()
    found = {re.sub(r"\s", "", m).upper() for m in re.findall(r"\b(am[45]|lga\s?(?:1200|1700|1851))\b", t)}
    if re.search(r"\b1700\b", t):
        found.add("LGA1700")
    if re.search(r"\b1200\b", t):
        found.add("LGA1200")
    if re.search(r"\b1851\b", t):
        found.add("LGA1851")
    return found or None


def extract_facts(slot: str, title: str) -> dict:
    """Factos de compatibilidade de uma peça, a partir do título (chave ausente = desconhecido)."""
    facts: dict = {}
    if slot == "cpu":
        facts["socket"] = detect_cpu_socket(title)
    elif slot == "motherboard":
        facts["socket"] = detect_board_socket(title)
        facts["ram_type"] = detect_ram_type(title)
        facts["form_factor"] = _form_factor(title)
    elif slot == "ram":
        facts["ram_type"] = detect_ram_type(title)
        facts["gb"] = _ram_gb(title)
    elif slot == "gpu":
        facts["min_psu"] = gpu_min_psu(title)
    elif slot == "psu":
        facts["watts"] = _psu_watts(title)
    elif slot == "case":
        facts["forms"] = _case_forms(title)
    elif slot == "cooler":
        facts["sockets"] = _cooler_sockets(title)
    return {k: v for k, v in facts.items() if v is not None}


# ---------- Verificação de uma combinação ----------
def check_build(selection: dict[str, Candidate]) -> tuple[list[str], list[str]]:
    """(problemas, avisos) de uma combinação de peças. Problema = não encaixa; aviso = não se conseguiu confirmar."""
    cpu, board, ram, gpu, psu, case, cooler = (selection.get(s) for s in ("cpu", "motherboard", "ram", "gpu", "psu", "case", "cooler"))
    issues: list[str] = []
    warnings: list[str] = []

    parts = {}
    if cpu:
        parts["cpu"] = cpu.title
    if board:
        parts["motherboard"] = board.title
    if ram:
        parts["ram"] = ram.title
    if gpu:
        parts["gpu"] = gpu.title
    if psu and psu.facts.get("watts"):
        parts["psu_watts"] = psu.facts["watts"]
    report = check_compatibility(parts)
    issues += report.issues

    # RAM contra o tipo que a própria placa indica no título (algumas placas B760 existem em DDR4 e DDR5)
    if board and ram and board.facts.get("ram_type") and ram.facts.get("ram_type") \
            and board.facts["ram_type"] != ram.facts["ram_type"]:
        msg = f"Memória {ram.facts['ram_type']} não encaixa na placa-mãe ({board.facts['ram_type']})."
        if msg not in issues:
            issues.append(msg)

    if board and case:
        bf, forms = board.facts.get("form_factor"), case.facts.get("forms")
        if bf and forms and bf not in forms:
            issues.append(f"Placa-mãe {bf} não cabe na caixa (aceita {', '.join(sorted(forms))}).")
        elif not bf or not forms:
            warnings.append("Não consegui confirmar se a placa-mãe cabe na caixa (fator de forma não indicado).")

    if cooler:
        sockets = cooler.facts.get("sockets")
        socket = (cpu.facts.get("socket") if cpu else None) or (board.facts.get("socket") if board else None)
        if socket and sockets and socket not in sockets:
            issues.append(f"Cooler não indica suporte para {socket} (indica {', '.join(sorted(sockets))}).")
        elif socket and not sockets:
            warnings.append("Não consegui confirmar se o cooler serve no socket do processador.")

    if gpu and psu and not psu.facts.get("watts"):
        warnings.append("Não consegui ler a potência da fonte.")
    if gpu and not gpu.facts.get("min_psu"):
        warnings.append("Não conheço a potência recomendada desta placa gráfica.")
    if cpu and board and not (cpu.facts.get("socket") and board.facts.get("socket")):
        warnings.append("Não consegui confirmar o socket do processador e da placa-mãe.")
    return issues, list(dict.fromkeys(warnings))


# ---------- Escolha da melhor combinação ----------
def best_build(options: dict[str, list[Candidate]], budget: Optional[float] = None, top_k: int = TOP_K) -> Optional[Build]:
    """Entre as `top_k` opções mais baratas de cada peça, a combinação compatível de menor custo total.
    Sem combinação compatível, devolve a que tem menos problemas (e o menor custo), com os problemas listados.
    Peças esgotadas ou usadas só entram se não houver outra opção."""
    slots = [s for s in SLOTS if options.get(s)]
    if not slots:
        return None
    pools: list[list[Candidate]] = []
    for s in slots:
        ordered = sorted(options[s], key=lambda c: c.total)
        in_stock = [c for c in ordered if c.in_stock]
        not_used = [c for c in in_stock if c.condition != "used"]          # usados só se não houver outra opção
        pools.append((not_used or in_stock or ordered)[:top_k])

    best: Optional[tuple[tuple, Build]] = None
    for combo in itertools.product(*pools):
        selection = dict(zip(slots, combo))
        total = round(sum(c.total for c in combo), 2)
        issues, warnings = check_build(selection)
        over = budget is not None and total > budget
        key = (len(issues), over, total)
        if best is None or key < best[0]:
            best = (key, Build(selection, total, issues, warnings, None if budget is None else not over))
    return best[1] if best else None


# ---------- Pesquisa das peças ----------
def part_term(slot: str, text: str) -> str:
    """Termo de pesquisa de uma peça: o que o utilizador escreveu, com a categoria à frente se ele não a escreveu."""
    text = text.strip()
    word = _SLOT_WORDS.get(slot)
    if word and not re.search(word[1], text, re.I):
        return f"{word[0]} {text}"
    return text


def title_fits_slot(slot: str, title: str) -> bool:
    """O título parece mesmo esta peça (e não um portátil, um acessório ou outra coisa)."""
    must, reject = _TITLE_MUST.get(slot), _TITLE_REJECT.get(slot)
    if must and not re.search(must, title, re.I):
        return False
    return not (reject and re.search(reject, title, re.I))


_SPEC_TOKEN = re.compile(r"^\d+(?:[.,]\d+)?(?:gb|tb|mb|w|mhz|ghz|hz)$|^\d+x\d+(?:gb)?$|^\d{1,2}$")   # 32GB, 650W, 3200MHz, 5: variam entre kits/lojas
_STOPWORDS = {"de", "da", "do", "para", "com", "e", "a", "o", "pc", "the", "and", "with"}


def wanted_tokens(slot: str, wanted: str) -> list[str]:
    """Palavras e modelos que o título tem de conter (em minúsculas): o que o utilizador escreveu, sem a palavra da
    categoria («fonte», «memória»...) nem especificações que variam entre kits («32GB», «650W»)."""
    word = _SLOT_WORDS.get(slot)
    out = []
    for tok in re.findall(r"[a-z0-9][a-z0-9.\-]*", (wanted or "").lower()):
        tok = tok.strip(".-")
        if len(tok) < 2 or tok in _STOPWORDS or _SPEC_TOKEN.match(tok) or (word and re.search(word[1], tok, re.I)):
            continue
        out.append(tok)
    return out


def candidates_from(slot: str, ranked: list[RankedProduct], limit: int = 12, wanted: str = "") -> list[Candidate]:
    tokens = wanted_tokens(slot, wanted)
    out: list[Candidate] = []
    for item in ranked:
        p = item.product
        if not title_fits_slot(slot, p.title) or p.price <= 0:
            continue
        low = p.title.lower()
        if any(tok not in low for tok in tokens):        # «Ryzen 5 7600» não aceita «A8-7600»
            continue
        out.append(Candidate(slot=slot, title=p.title, store=p.store, url=p.url, price=p.price, total=item.total_cost,
                             in_stock=p.in_stock, image=p.image_url, facts=extract_facts(slot, p.title),
                             condition=p.condition))
    out.sort(key=lambda c: c.total)
    return out[:limit]


def search_parts(
    wanted: dict[str, str],
    search: Callable[[str], list[RankedProduct]],
    workers: int = 3,
    on_slot: Optional[Callable[[str, int], None]] = None,
) -> dict[str, list[Candidate]]:
    """Pesquisa cada peça pedida (em paralelo, `workers` de cada vez). `search(termo)` devolve os resultados já ordenados
    pelo Grupo 3. Uma peça que falhe fica sem opções; as outras continuam."""
    slots = [s for s in SLOTS if (wanted.get(s) or "").strip()]

    def one(slot: str) -> tuple[str, list[Candidate]]:
        try:
            cands = candidates_from(slot, search(part_term(slot, wanted[slot])), wanted=wanted[slot])
        except Exception:                          # noqa: BLE001 - uma peça a falhar não pode deitar abaixo as outras
            cands = []
        if on_slot:
            try:
                on_slot(slot, len(cands))
            except Exception:                      # noqa: BLE001
                pass
        return slot, cands

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return dict(pool.map(one, slots))


def explain_missing(wanted: dict[str, str], options: dict[str, list[Candidate]]) -> list[str]:
    """Peças pedidas para as quais não se encontrou nenhuma opção."""
    return [s for s in SLOTS if (wanted.get(s) or "").strip() and not options.get(s)]


__all__ = ["SLOTS", "SLOT_LABELS", "SLOT_EXAMPLES", "OPTIONAL_SLOTS", "SOCKET_RAM", "Candidate", "Build", "extract_facts",
           "check_build", "best_build", "part_term", "title_fits_slot", "candidates_from", "search_parts", "explain_missing"]
