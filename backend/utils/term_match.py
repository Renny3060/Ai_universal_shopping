"""Comparação de palavras do pedido com o título de um produto (igual em todas as lojas).

Antes comparava-se por SUBSTRING: "air" casava com "chair"/"repair", "pro" com "produto", "rato" com "prato".
Aqui as palavras comparam-se INTEIRAS, com:
- acentos e maiúsculas ignorados;
- plural simples tolerado (capacete/capacetes, portátil/portáteis, televisão/televisões, monitor/monitores);
- letras e algarismos colados separados ("RTX5060Ti" -> rtx, 5060, ti);
- sinónimos entre línguas para os nomes de produto mais comuns (rato = mouse = ratón), porque lojas de
  Espanha, França ou dos EUA escrevem o título na língua delas.

Também diz que palavras são de CATEGORIA (placa, gráfica, portátil...): com um número de modelo no pedido
("placa gráfica rtx 5060") os títulos costumam não as ter ("MSI GeForce RTX 5060"), por isso podem faltar.
E que palavras são só DESCRITIVAS (novo, barato, polegadas...): nunca se exigem no título."""
import re
import unicodedata
from functools import lru_cache

STOPWORDS = {"de", "da", "do", "das", "dos", "para", "com", "the", "and", "por", "um", "uma", "em", "ate",
             "mais", "menos", "max", "maximo", "euros", "euro", "with", "for", "con", "pour", "avec", "und", "mit"}

# Palavras que descrevem o pedido mas raramente estão no título (ou são tratadas por outros filtros: estado, orçamento).
SOFT_WORDS = {
    "novo", "nova", "novos", "novas", "usado", "usada", "usados", "usadas", "recondicionado", "recondicionada",
    "segunda", "mao", "barato", "barata", "baratos", "baratas", "bom", "boa", "bons", "boas", "melhor", "melhores",
    "original", "originais", "qualidade", "preco", "precos", "promocao", "oferta", "polegada", "polegadas", "inch",
    "inches", "pulgada", "pulgadas", "pouces", "sem", "fios", "quero", "procuro", "comprar", "algo", "tipo",
    "new", "used", "cheap", "best", "nuevo", "nueva", "barato",
}

# Grupos de sinónimos (já sem acentos). A 1.ª palavra é só um nome; todas valem o mesmo.
_SYNONYM_GROUPS = [
    ["portatil", "laptop", "notebook", "portable", "portatile", "ordinateur"],
    ["telemovel", "smartphone", "telefone", "movil", "celular", "phone", "telephone", "telefono", "handy"],
    ["auscultador", "auricular", "headphone", "headset", "earbud", "earphone", "fone", "kopfhorer", "cuffie"],
    ["rato", "mouse", "raton", "souris", "maus"],
    ["teclado", "keyboard", "clavier", "tastatur", "tastiera"],
    ["monitor", "ecra", "pantalla", "screen", "display", "ecran", "moniteur", "bildschirm"],
    ["televisao", "televisor", "television", "tv", "televiseur", "fernseher"],
    ["tablet", "tablette"],
    ["frigorifico", "refrigerator", "fridge", "nevera", "refrigerador", "refrigerateur", "kuhlschrank"],
    ["capacete", "helmet", "casco", "helm"],
    ["sapatilha", "sneaker", "zapatilla", "trainer", "tenis", "basket"],
    ["relogio", "watch", "reloj", "montre", "smartwatch", "uhr"],
    ["bicicleta", "bike", "bicycle", "velo", "fahrrad"],
    ["cadeira", "chair", "silla", "chaise", "stuhl"],
    ["mochila", "backpack", "rucksack"],
    ["aspirador", "vacuum", "aspiradora", "aspirateur", "staubsauger"],
    ["coluna", "speaker", "altavoz", "enceinte", "lautsprecher"],
    ["camara", "camera", "kamera"],
    ["consola", "console", "konsole"],
    ["jogo", "game", "juego", "jeu", "spiel"],
    ["impressora", "printer", "impresora", "imprimante", "drucker"],
    ["memoria", "ram", "memory", "speicher"],
    ["disco", "disk", "drive", "hdd"],
    ["processador", "processor", "procesador", "processeur", "cpu"],
    ["placa", "tarjeta", "card", "carte", "board", "karte", "gpu", "motherboard", "mainboard"],
    ["grafica", "grafico", "graphics", "graphic", "graphique", "gpu", "geforce", "radeon", "video"],
    ["mae", "motherboard", "mainboard", "madre"],
    ["carro", "automovel", "coche", "car", "auto", "voiture"],
    ["mota", "moto", "motocicleta", "motorcycle", "motorbike"],
    ["carregador", "charger", "cargador", "chargeur"],
    ["colchao", "mattress", "colchon", "matelas"],
    ["sofa", "couch"],
    ["maquina", "machine", "maquinas"],
    ["lavar", "washing", "lavadora", "lavatrice"],
]

# Palavras de categoria: podem faltar no título quando o pedido tem um número de modelo.
CATEGORY_WORDS = {
    "placa", "grafica", "grafico", "tarjeta", "graphics", "card", "gpu", "portatil", "laptop", "notebook",
    "computador", "pc", "desktop", "monitor", "ecra", "telemovel", "smartphone", "telefone", "memoria", "ram",
    "processador", "processor", "cpu", "disco", "mae", "motherboard", "televisao", "televisor", "tablet",
    "consola", "console", "auscultador", "auricular", "headphone", "carro", "mota", "moto", "relogio",
    "smartwatch", "camara", "camera", "impressora", "printer", "coluna", "speaker", "rato", "mouse", "teclado",
    "keyboard", "capacete", "helmet", "video", "jogo", "game",
}


def fold(text: str) -> str:
    """Minúsculas e sem acentos."""
    t = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


@lru_cache(maxsize=4096)
def singular(word: str) -> str:
    """Forma comparável de uma palavra (plural simples e -il/-éis do português). Não é gramática:
    só tem de dar o mesmo resultado para as duas formas da mesma palavra."""
    w = word
    if len(w) <= 3 or w.isdigit():
        return w
    for suf, rep in (("oes", "ao"), ("aes", "ao"), ("eis", "el"), ("ns", "m")):
        if w.endswith(suf) and len(w) > len(suf) + 2:
            return w[: -len(suf)] + rep
    if w.endswith("il"):                       # portátil -> portatel (= portáteis)
        return w[:-2] + "el"
    if w.endswith("es") and len(w) > 4 and w[-3] in "rzsx":
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _build_synonyms() -> dict[str, frozenset[str]]:
    out: dict[str, set[str]] = {}
    for group in _SYNONYM_GROUPS:
        forms = {singular(w) for w in group}
        for f in forms:
            out.setdefault(f, set()).update(forms)
    return {k: frozenset(v) for k, v in out.items()}


_SYNONYMS = _build_synonyms()
_CATEGORY_FORMS = {singular(w) for w in CATEGORY_WORDS}
_SOFT_FORMS = {singular(w) for w in SOFT_WORDS}


def title_tokens(title: str) -> set[str]:
    """Palavras do título na forma comparável, incluindo as partes de palavras coladas a números."""
    t = fold(title)
    out: set[str] = set()
    for tok in re.findall(r"[a-z0-9]+", t):
        out.add(singular(tok))
        parts = re.findall(r"[a-z]+|\d+", tok)
        if len(parts) > 1:
            out.update(singular(p) for p in parts)
    return out


def word_in(word: str, tokens: set[str]) -> bool:
    """A palavra do pedido (ou um sinónimo) está no título (tokens de title_tokens)."""
    w = singular(fold(word))
    if w in tokens:
        return True
    return any(s in tokens for s in _SYNONYMS.get(w, ()))


def is_category_word(word: str) -> bool:
    return singular(fold(word)) in _CATEGORY_FORMS


def is_soft_word(word: str) -> bool:
    w = fold(word)
    return w in SOFT_WORDS or singular(w) in _SOFT_FORMS


def query_terms(query: str) -> list[str]:
    """Palavras só de letras do pedido, com 3+ letras, sem stopwords nem palavras descritivas."""
    return [w for w in re.findall(r"[a-z]+", fold(query))
            if len(w) >= 3 and w not in STOPWORDS and not is_soft_word(w)]


def number_in(number: str, title: str) -> bool:
    """Número de modelo no título sem fazer parte de outro número ("5060" não casa com "50600")."""
    return re.search(rf"(?<!\d){re.escape(number)}(?!\d)", fold(title)) is not None
