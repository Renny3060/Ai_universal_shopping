"""Língua, país e moeda de apresentação.

Os textos de origem estão em português (PT-PT) e SÃO a chave: `t("Pesquisar")` devolve a tradução na língua da sessão
e, se não houver tradução, o próprio texto em português (nunca uma chave técnica). Os catálogos estão em backend/locales/.

A língua e a moeda de apresentação ficam em `ContextVar`s: cada sessão do Streamlit corre na sua thread, por isso duas
pessoas ao mesmo tempo (uma em inglês, outra em espanhol) não se misturam. A moeda interna de todos os cálculos continua a
ser o EUR; só a APRESENTAÇÃO converte (taxas do BCE, ver services/currency.py)."""
from contextvars import ContextVar
from typing import Optional

LANGUAGES = {"pt": "Português", "en": "English", "es": "Español"}
DEFAULT_LANGUAGE = "pt"

_lang: ContextVar[str] = ContextVar("uas_lang", default=DEFAULT_LANGUAGE)
_cur: ContextVar[str] = ContextVar("uas_currency", default="EUR")

_catalogs: dict[str, dict[str, str]] = {}


def normalize_language(value: Optional[str]) -> str:
    """'en-US' -> 'en'; desconhecida ou vazia -> a língua por defeito."""
    code = (value or "").strip().lower().replace("_", "-").split("-")[0]
    return code if code in LANGUAGES else DEFAULT_LANGUAGE


def set_language(value: Optional[str]) -> str:
    code = normalize_language(value)
    _lang.set(code)
    return code


def language() -> str:
    return _lang.get()


def set_currency(code: Optional[str]) -> str:
    cur = (code or "EUR").strip().upper()
    _cur.set(cur if cur in CURRENCY_NAMES else "EUR")
    return _cur.get()


def currency() -> str:
    return _cur.get()


def _catalog(lang: str) -> dict[str, str]:
    if lang not in _catalogs:
        if lang == "en":
            from backend.locales.en import CATALOG
        elif lang == "es":
            from backend.locales.es import CATALOG
        else:
            CATALOG = {}
        _catalogs[lang] = CATALOG
    return _catalogs[lang]


def t(msgid: str, **params) -> str:
    """Tradução na língua da sessão. Os {marcadores} são preenchidos com `params`, mesmo quando falta a tradução."""
    text = _catalog(_lang.get()).get(msgid, msgid)
    if params:
        for candidate in (text, msgid):                  # primeiro a tradução; se os marcadores não servirem, o original
            try:
                return candidate.format(**params)
            except (KeyError, IndexError, ValueError):
                continue
        return msgid                                     # nunca rebenta por causa de um texto
    return text


_compiled: dict[str, list] = {}


def _patterns(lang: str) -> list:
    if lang not in _compiled:
        import re
        from backend.locales.patterns import PATTERNS
        idx = {"en": 1, "es": 2}[lang]
        _compiled[lang] = [(re.compile(p[0], re.S), p[idx]) for p in PATTERNS]
    return _compiled[lang]


def t_dyn(msg):
    """Traduz textos GERADOS pelo backend (avisos, motivos de rejeição, alertas...), que chegam já em português e por vezes com
    valores no meio. Procura primeiro uma tradução exata e depois um modelo (backend/locales/patterns.py); se nada serve,
    devolve o texto como está (português), nunca um erro."""
    lang = _lang.get()
    if lang == DEFAULT_LANGUAGE or not isinstance(msg, str) or not msg or len(msg) > 500:        # texto enorme: sem modelos (custaria CPU)
        return msg
    cat = _catalog(lang)
    if msg in cat:
        return cat[msg]
    if " | " in msg:
        return " | ".join(t_dyn(part) for part in msg.split(" | "))
    for rx, template in _patterns(lang):
        m = rx.fullmatch(msg)
        if m:
            return template.format(*[t_dyn(g) for g in m.groups()])
    return msg


# ---------- Moeda ----------
CURRENCY_NAMES = {
    "EUR": "Euro", "USD": "US Dollar", "GBP": "British Pound", "CAD": "Canadian Dollar", "AUD": "Australian Dollar",
    "NZD": "New Zealand Dollar", "JPY": "Japanese Yen", "CNY": "Chinese Yuan", "HKD": "Hong Kong Dollar", "SGD": "Singapore Dollar",
    "KRW": "South Korean Won", "INR": "Indian Rupee", "CHF": "Swiss Franc", "SEK": "Swedish Krona", "NOK": "Norwegian Krone",
    "DKK": "Danish Krone", "PLN": "Polish Zloty", "CZK": "Czech Koruna", "HUF": "Hungarian Forint", "RON": "Romanian Leu",
    "BGN": "Bulgarian Lev", "TRY": "Turkish Lira", "BRL": "Brazilian Real", "MXN": "Mexican Peso", "ZAR": "South African Rand",
    "ILS": "Israeli Shekel", "THB": "Thai Baht", "IDR": "Indonesian Rupiah", "MYR": "Malaysian Ringgit", "PHP": "Philippine Peso",
}
# Só símbolos sem ambiguidade; os outros (kr, R...) aparecem com o código de 3 letras.
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "JPY": "¥", "KRW": "₩", "INR": "₹", "BRL": "R$", "CAD": "CA$", "AUD": "A$",
           "NZD": "NZ$", "HKD": "HK$", "SGD": "S$", "MXN": "MX$", "PLN": "zł", "TRY": "₺", "ILS": "₪", "THB": "฿", "PHP": "₱"}
NO_DECIMALS = {"JPY", "KRW", "IDR", "HUF"}


def rate(cur: str) -> Optional[float]:
    """Unidades de `cur` por 1 EUR (cache; nunca faz pedidos de rede durante a apresentação)."""
    from backend.services.currency import get_rates
    return get_rates(allow_refresh=False)["rates"].get(cur)


def convert_from_eur(amount: float, cur: Optional[str] = None) -> Optional[float]:
    cur = (cur or _cur.get()).upper()
    if cur == "EUR":
        return float(amount)
    r = rate(cur)
    return float(amount) * r if r and r > 0 else None


def format_amount(amount: float, cur: str, lang: Optional[str] = None) -> str:
    """Formata um valor JÁ na moeda `cur`, ao gosto da língua: pt '1 234,50 €', es '1.234,50 €', en '€1,234.50'."""
    lang = lang or _lang.get()
    cur = cur.upper()
    digits = 0 if cur in NO_DECIMALS else 2
    sign = "-" if amount < 0 else ""
    whole, _, dec = f"{abs(amount):,.{digits}f}".partition(".")
    symbol = SYMBOLS.get(cur, cur)
    if lang == "en":
        number = f"{whole}.{dec}" if dec else whole
        return f"{sign}{symbol}{number}" if cur in SYMBOLS else f"{sign}{symbol} {number}"
    sep = "." if lang == "es" else " "
    number = whole.replace(",", sep) + (f",{dec}" if dec else "")
    return f"{sign}{number} {symbol}"


def money(eur_amount, cur: Optional[str] = None, lang: Optional[str] = None) -> str:
    """Valor em EUR -> texto na moeda de apresentação da sessão. Valor inválido -> '—'; moeda sem taxa -> volta ao EUR."""
    try:
        v = float(eur_amount)
    except (TypeError, ValueError):
        return "—"
    target = (cur or _cur.get()).upper()
    converted = convert_from_eur(v, target)
    if converted is None:
        target, converted = "EUR", v
    return format_amount(converted, target, lang)


def symbol(cur: Optional[str] = None) -> str:
    cur = (cur or _cur.get()).upper()
    return SYMBOLS.get(cur, cur)


# ---------- Países ----------
# código -> (pt, en, es). Os países com lojas na app e os principais mercados; a moeda por defeito vem de currency.py.
COUNTRIES = {
    "PT": ("Portugal", "Portugal", "Portugal"), "ES": ("Espanha", "Spain", "España"), "FR": ("França", "France", "Francia"),
    "DE": ("Alemanha", "Germany", "Alemania"), "IT": ("Itália", "Italy", "Italia"), "NL": ("Países Baixos", "Netherlands", "Países Bajos"),
    "BE": ("Bélgica", "Belgium", "Bélgica"), "IE": ("Irlanda", "Ireland", "Irlanda"), "AT": ("Áustria", "Austria", "Austria"),
    "FI": ("Finlândia", "Finland", "Finlandia"), "GR": ("Grécia", "Greece", "Grecia"), "LU": ("Luxemburgo", "Luxembourg", "Luxemburgo"),
    "GB": ("Reino Unido", "United Kingdom", "Reino Unido"), "US": ("Estados Unidos", "United States", "Estados Unidos"),
    "CA": ("Canadá", "Canada", "Canadá"), "AU": ("Austrália", "Australia", "Australia"), "NZ": ("Nova Zelândia", "New Zealand", "Nueva Zelanda"),
    "JP": ("Japão", "Japan", "Japón"), "CN": ("China", "China", "China"), "HK": ("Hong Kong", "Hong Kong", "Hong Kong"),
    "SG": ("Singapura", "Singapore", "Singapur"), "KR": ("Coreia do Sul", "South Korea", "Corea del Sur"), "IN": ("Índia", "India", "India"),
    "CH": ("Suíça", "Switzerland", "Suiza"), "SE": ("Suécia", "Sweden", "Suecia"), "NO": ("Noruega", "Norway", "Noruega"),
    "DK": ("Dinamarca", "Denmark", "Dinamarca"), "PL": ("Polónia", "Poland", "Polonia"), "CZ": ("Chéquia", "Czechia", "Chequia"),
    "HU": ("Hungria", "Hungary", "Hungría"), "RO": ("Roménia", "Romania", "Rumanía"), "BG": ("Bulgária", "Bulgaria", "Bulgaria"),
    "TR": ("Turquia", "Türkiye", "Turquía"), "BR": ("Brasil", "Brazil", "Brasil"), "MX": ("México", "Mexico", "México"),
    "ZA": ("África do Sul", "South Africa", "Sudáfrica"), "IL": ("Israel", "Israel", "Israel"), "TH": ("Tailândia", "Thailand", "Tailandia"),
    "ID": ("Indonésia", "Indonesia", "Indonesia"), "MY": ("Malásia", "Malaysia", "Malasia"), "PH": ("Filipinas", "Philippines", "Filipinas"),
}
_LANG_INDEX = {"pt": 0, "en": 1, "es": 2}


def country_name(code: str, lang: Optional[str] = None) -> str:
    names = COUNTRIES.get((code or "").upper())
    return names[_LANG_INDEX.get(lang or _lang.get(), 0)] if names else (code or "")


def default_currency_for(country: str) -> str:
    """Moeda habitual do país (EUR na zona euro). Países fora da lista -> EUR."""
    from backend.services.currency import currency_for_country
    return currency_for_country(country)
