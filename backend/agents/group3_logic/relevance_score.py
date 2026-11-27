"""Relevância de cada resultado para o que foi pedido (penalização suave no ranking "melhor valor").

Problema medido: numa pesquisa por "elden ring" apareciam capítulos de e-books e mangás a 0,49 € à frente do jogo,
porque o ranking só via preço e estado. Aqui juntam-se duas verificações baratas, sem LLM:
1. COBERTURA: que fração das palavras do pedido aparece no título (só com 2+ palavras no pedido);
2. MARCADORES de livro/merchandising (vol., kindle, mangá, póster...) quando o pedido não os menciona.
É uma penalização, nunca uma exclusão: o artigo continua visível, com um aviso, e a ordenação "menor custo" ignora-a."""
import re
import unicodedata
from typing import Optional

from backend.agents.group3_logic.relevance_rules import query_words
from backend.utils.term_match import is_soft_word, title_tokens, word_in

COVERAGE_PENALTY = 30.0         # pontos retirados quando nenhuma palavra do pedido está no título (proporcional)
MARKER_PENALTY = 20.0
LOW_COVERAGE_WARNING = "Pouco relevante: o título não tem todas as palavras do pedido."
MARKER_WARNING = "Pode ser um livro ou artigo de merchandising, não o produto pedido."

# "edition" fica de fora de propósito: "Deluxe Edition" é normal em jogos.
_MARKERS = re.compile(
    r"\b(?:vol\.?|volume|tome|tomo|livro|libro|book|ebook|e-book|kindle|manga|mangá|comic|c[óo]mic|cap[ií]tulo|chapter|"
    r"guia|guide|poster|p[óo]ster|sticker|autocolante|artbook|ornament|ornamento|acrylic|acr[ií]lico|llavero|llaveros|"
    r"chaveiro|figurine|estatueta|lienzo|wall art|mouse ?pad|alfombrilla|desk mat|figuras?|figures?)\b", re.I)
# Numeração de volumes no fim do título ("... T11: 11", "...: 9"): típico de livros e coleções, raro em produtos.
_VOLUME_SUFFIX = re.compile(r":\s*\d{1,3}\s*$")


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 4 and w.endswith("s") else w


def coverage(title: str, wanted_text: str) -> Optional[float]:
    """Fração (0 a 1) das palavras do pedido presentes no título; None se o pedido tem menos de 2 palavras úteis."""
    words = [w for w in query_words(wanted_text) if not is_soft_word(w)]
    if len(words) < 2:
        return None
    tokens = title_tokens(title)          # palavras inteiras (e sinónimos): "air" já não conta em "chair"
    return sum(1 for w in words if word_in(w, tokens)) / len(words)


def has_marker(title: str, wanted_text: str) -> Optional[str]:
    """O marcador de livro/merchandising presente no título e ausente do pedido, ou None."""
    q = _fold(wanted_text)
    folded = _fold(title)
    suffix = _VOLUME_SUFFIX.search(folded)
    if suffix and suffix.group(0) not in q:
        return suffix.group(0)
    for m in _MARKERS.finditer(folded):
        if _stem(m.group(0).rstrip(".")) not in q:
            return m.group(0)
    return None


def penalty(title: str, wanted_text: str) -> tuple[float, list[str]]:
    """(pontos a retirar, avisos) para um título face ao pedido."""
    if not (wanted_text or "").strip():
        return 0.0, []
    pts, warnings = 0.0, []
    cov = coverage(title, wanted_text)
    if cov is not None and cov < 1.0:
        pts += COVERAGE_PENALTY * (1.0 - cov)
        if cov < 0.5:
            warnings.append(LOW_COVERAGE_WARNING)
    if has_marker(title, wanted_text):
        pts += MARKER_PENALTY
        warnings.append(MARKER_WARNING)
    return pts, warnings
