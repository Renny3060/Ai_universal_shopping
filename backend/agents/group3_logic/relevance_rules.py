"""Filtro geral de "isto não é o artigo que pediste", para TODAS as lojas.

Problema: o título tem a palavra pesquisada mas o artigo é outro (carro de brinquedo "Audi TT",
mala "para monitor 24", capa "para iPhone"). Duas regras determinísticas, sem LLM:

1. Contexto de acessório: se nenhuma palavra do pedido aparece ANTES de "para / compatível com /
   for / pour...", o título descreve um acessório desse artigo. "Mala Portátil para Monitor 24"
   (pedido "monitor 24") é rejeitada; "Monitor 24 para escritório" e "Memória RAM para portátil"
   (pedido "memória RAM") ficam.
2. Brinquedos, miniaturas e merchandising: palavras como brinquedo, miniatura, escala 1:18, lego,
   poster, autocolante. Só contam se o pedido não as menciona (quem pesquisa "lego" quer lego) e
   não se aplicam na vertical "general" (lojas de brinquedos e de casa).

Nada disto é por loja: funciona igual em qualquer loja nova."""
import re
import unicodedata
from typing import Optional

from backend.schemas.ranking import RankedProduct, RejectedProduct
from backend.utils.query_cleaning import clean_search_term
from backend.utils.term_match import is_category_word, title_tokens, word_in

_STOPWORDS = {"de", "da", "do", "das", "dos", "para", "com", "the", "and", "por", "um", "uma",
              "em", "ate", "mais", "menos", "max", "maximo", "euros", "euro"}

_ACCESSORY_MARKER = re.compile(
    r"\b(?:para|pra|compativel(?:\s+com)?|compatible(?:\s+with)?|for|pour|fits|suitable\s+for|"
    r"adaptavel|destinado\s+a)\b"
)

# Palavras (já sem acentos, minúsculas) de artigos que NÃO são o produto principal.
_TOY_WORDS = [
    "brinquedo", "brinquedos", "juguete", "juguetes", "toy", "toys", "miniatura", "miniaturas",
    "maqueta", "maquete", "lego", "playmobil", "hot wheels", "matchbox", "diecast", "die-cast",
    "die cast", "telecomandado", "peluche", "boneco", "bonecos", "boneca", "bonecas", "figura de acao",
]
_MERCH_WORDS = [
    "poster", "posters", "autocolante", "autocolantes", "sticker", "stickers", "adesivo", "adesivos",
    "puzzle", "funko", "porta-chaves", "porta chaves", "chaveiro", "chaveiros", "keychain",
    "t-shirt", "tshirt", "caneca", "canecas",
]
# Escala de modelos: 1:18, 1/24, 1:43... (não apanha 16:9 nem 21:9)
_SCALE = re.compile(r"(?<![\d:/])1\s?[:/]\s?(?:8|10|12|14|16|18|20|24|32|36|43|64|87)(?![\d])")

# Peças de substituição e componentes soltos de outro artigo. Só marcadores INEQUÍVOCOS: "ventoinha"
# ou "cooler" sozinhos aparecem em placas gráficas verdadeiras ("Dual Fan", "3 ventoinhas").
_PARTS_WORDS = [
    "substituicao", "reposicao", "replacement", "repuesto", "recambio",
    "remplacement", "ersatz", "spare part", "spare parts", "pecas de reposicao", "peca de reposicao",
    "backplate", "back plate", "thermal pad", "thermal pads", "pasta termica", "waterblock",
    "water block", "bloco de agua", "shroud", "riser cable", "bracket",
]

# Consumíveis vendidos como "de substituição" (tinteiros, filtros, baterias): quem os procura quer-los.
_CONSUMABLE_WORDS = [
    "tinteiro", "tinteiros", "toner", "cartucho", "cartuchos", "cartridge", "cartridges", "ink",
    "filtro", "filtros", "filter", "filters", "bateria", "baterias", "battery", "pilha", "pilhas",
    "lamina", "laminas", "blade", "blades", "escova", "escovas", "brush", "lampada", "lampadas", "bulb",
]
# Nomes de acessórios que, quando vêm ANTES das palavras pedidas, dizem que o artigo é o acessório:
# "Capa Spigen iPhone 15", "Película Vidro Temperado Galaxy S24", "Carregador Samsung 25W" (pedido "samsung galaxy").
_LEADING_ACCESSORIES = [
    "capa", "capas", "funda", "fundas", "case", "cover", "coque", "hulle", "pelicula", "peliculas", "protetor",
    "protector", "protecteur", "vidro", "cristal", "tempered", "screen protector", "carregador", "carregadores",
    "charger", "cargador", "chargeur", "cabo", "cabos", "cable", "adaptador", "adapter", "adaptateur",
    "suporte", "soporte", "stand", "mount", "bolsa", "mala", "estojo", "sleeve", "skin", "bracelete",
    "correia", "strap", "band", "pulseira", "mochila", "comando", "controlador", "teclado para",
    "caso", "patins", "skates", "feet", "fita", "fitas", "grip", "grips", "tape", "almofada", "base",
    "tapete", "mousepad", "refil",
]

# A peça de substituição só é rejeitada em tecnologia: em carros e motos as peças são o que se procura.
_PARTS_LABEL = "peça de substituição"

_GROUPS = [
    ("brinquedo ou miniatura", _TOY_WORDS),
    ("merchandising", _MERCH_WORDS),
    ("peça de substituição", _PARTS_WORDS),
]


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip()


def query_words(wanted_text: str) -> list[str]:
    """Palavras significativas do pedido (sem orçamento, stopwords nem palavras de 1 a 2 letras)."""
    q = _fold(clean_search_term(wanted_text or ""))
    return [w for w in re.findall(r"[a-z0-9]+", q)
            if len(w) >= 3 and w not in _STOPWORDS and not w.isdigit()]


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 4 and w.endswith("s") else w


def _word_in(text: str, word: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def _asks_for(query_norm: str, word: str) -> bool:
    # palavra inteira (plural tolerado): "lego" não está em "legion", "toy" não está em "toyota"
    return re.search(rf"(?<![a-z0-9]){re.escape(_stem(word))}(?:e?s)?(?![a-z0-9])", query_norm) is not None


def _accessory_reason(title_norm: str, words: list[str]) -> Optional[str]:
    """Acessório "para <o artigo pedido>". Rejeita quando, antes do "para"/"compatível com", não há palavras do
    pedido, OU só há palavras que se repetem depois (a marca: "Logitech Para o Logitech G502, patins de PTFE")."""
    if not words:
        return None
    m = _ACCESSORY_MARKER.search(title_norm)
    if not m:
        return None
    head_tokens, tail_tokens = title_tokens(title_norm[:m.start()]), title_tokens(title_norm[m.end():])
    in_tail = {w for w in words if word_in(w, tail_tokens)}
    if not in_tail:
        return None
    in_head = {w for w in words if word_in(w, head_tokens)}
    if in_head and not in_head <= in_tail:
        return None
    return f"acessório \"{m.group(0)}\" (o artigo pedido só aparece depois de \"{m.group(0)}\")"


def _first_position(title_norm: str, words: list[str]) -> Optional[int]:
    """Posição da 1.ª palavra do título que é uma das `words` (ou sinónimo, plural tolerado)."""
    for m in re.finditer(r"[a-z0-9]+", title_norm):
        toks = title_tokens(m.group(0))
        if any(word_in(w, toks) for w in words):
            return m.start()
    return None


def _leading_accessory_reason(title_norm: str, query_norm: str, words: list[str]) -> Optional[str]:
    """Um acessório aparece antes do artigo pedido e o pedido não o menciona ("Capa iPhone 15",
    "Logitech cabo usb mouse"). A âncora é o NOME do artigo (rato, monitor...), se o pedido tiver um; senão a
    1.ª palavra pedida. Assim a marca à frente ("Logitech ...") não esconde o acessório."""
    if not words:
        return None
    nouns = [w for w in words if is_category_word(w)]
    anchor = _first_position(title_norm, nouns) if nouns else None
    if anchor is None:
        anchor = _first_position(title_norm, words)
    if anchor is None:
        return None
    head = title_norm[:anchor]
    for acc in _LEADING_ACCESSORIES:
        if _word_in(head, acc) and not _asks_for(query_norm, acc.split()[0]):
            return f"acessório \"{acc}\" (vem antes do artigo pedido)"
    return None


def _non_item_reason(title_norm: str, query_norm: str, vertical: Optional[str]) -> Optional[str]:
    if vertical == "general":
        return None
    for label, words in _GROUPS:
        if label == _PARTS_LABEL and (
            vertical in ("cars", "moto") or any(_word_in(title_norm, c) for c in _CONSUMABLE_WORDS)
        ):
            continue
        for w in words:
            if _word_in(title_norm, w) and not _asks_for(query_norm, w):
                return f"{label} (\"{w}\")"
    asks_toy = any(_asks_for(query_norm, w) for w in _TOY_WORDS)
    if _SCALE.search(title_norm) and not asks_toy and not re.search(r"\b(?:escala|1[:/]\d+)\b", query_norm):
        return "brinquedo ou miniatura (escala de modelo)"
    return None


def reason_for(title: str, wanted_text: str, vertical: Optional[str] = None) -> Optional[str]:
    t = _fold(title)
    q = _fold(wanted_text or "")
    words = query_words(wanted_text)
    return (_accessory_reason(t, words) or _leading_accessory_reason(t, q, words)
            or _non_item_reason(t, q, vertical))


def split_not_the_item(
    items: list[RankedProduct], wanted_text: str, vertical: Optional[str] = None,
) -> tuple[list[RankedProduct], list[RejectedProduct]]:
    """(mantidos, rejeitados). Sem texto de pedido não filtra nada."""
    if not (wanted_text or "").strip():
        return items, []
    keep: list[RankedProduct] = []
    out: list[RejectedProduct] = []
    for it in items:
        why = reason_for(it.product.title, wanted_text, vertical)
        if why:
            out.append(RejectedProduct(product=it.product, reason=f"não é o artigo pedido: {why}"))
        else:
            keep.append(it)
    return keep, out
