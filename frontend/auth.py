"""Quem está a usar a app: decisão de acesso e identificação do dono dos dados.

Em modo local (AUTH_REQUIRED=false) há um único utilizador, o dono "local". Em produção o acesso exige login OIDC
(`st.login`, com Google por exemplo) e o dono dos dados é o email VERIFICADO da conta, em minúsculas. A decisão está em
`resolve_identity`, uma função pura (sem Streamlit) para se poder testar a fundo: é aqui que se evita que alguém sem
conta, com email não verificado ou fora da lista do beta fechado chegue aos dados de outras pessoas."""
from dataclasses import dataclass
from typing import Optional

from backend.db.models import LOCAL_OWNER

REASON_LOGIN = "login"                   # tem de iniciar sessão
REASON_UNVERIFIED = "unverified"         # a conta não tem o email verificado
REASON_NOT_ALLOWED = "not_allowed"       # fora da lista de convidados (beta fechado)
REASON_NO_EMAIL = "no_email"             # o fornecedor de login não devolveu email

MAX_EMAIL = 254


@dataclass(frozen=True)
class Identity:
    owner: Optional[str]                 # None = sem acesso
    reason: str = ""
    email: Optional[str] = None
    subject: str = ""                    # `iss|sub` do fornecedor de login (identificador estável)


def normalize_email(email) -> Optional[str]:
    if not isinstance(email, str):
        return None
    e = email.strip().lower()
    if not e or len(e) > MAX_EMAIL or "@" not in e or e.startswith("@") or e.endswith("@") or any(c in e for c in " \t\r\n,;<>\""):
        return None
    return e


def resolve_identity(auth_required: bool, is_logged_in: bool, email=None, email_verified=None,
                     allowed: frozenset = frozenset()) -> Identity:
    """Decide o acesso. `email_verified` None (o fornecedor não o indica) conta como NÃO verificado: só se aceita True explícito."""
    if not auth_required:
        return Identity(LOCAL_OWNER)
    if not is_logged_in:
        return Identity(None, REASON_LOGIN)
    clean = normalize_email(email)
    if clean is None:
        return Identity(None, REASON_NO_EMAIL)
    if email_verified is not True:
        return Identity(None, REASON_UNVERIFIED, clean)
    if allowed and clean not in allowed:
        return Identity(None, REASON_NOT_ALLOWED, clean)
    if clean == LOCAL_OWNER:                          # o dono "local" é reservado: ninguém se pode fazer passar por ele
        return Identity(None, REASON_NO_EMAIL)
    return Identity(clean, "", clean)


MESSAGES = {
    REASON_LOGIN: "Inicia sessão para pesquisar, guardar favoritos e receber alertas.",
    REASON_UNVERIFIED: "A tua conta não tem o email verificado. Verifica-o no fornecedor de login e volta a entrar.",
    REASON_NOT_ALLOWED: "Esta conta ainda não tem acesso. O site está em beta fechado: pede um convite.",
    REASON_NO_EMAIL: "O fornecedor de login não partilhou um email válido, por isso não foi possível criar a tua conta.",
}


def current_identity() -> Identity:
    """Identidade do pedido atual, lida do Streamlit (`st.user`) e das definições."""
    import streamlit as st
    from backend.config import settings
    user = getattr(st, "user", None)
    logged = bool(getattr(user, "is_logged_in", False))
    get = (lambda k: user.get(k)) if user is not None and hasattr(user, "get") else (lambda k: None)
    ident = resolve_identity(settings.auth_required, logged, get("email") if logged else None,
                             get("email_verified") if logged else None, settings.allowed_email_set)
    if logged and ident.owner:
        import dataclasses
        sub = get("sub")
        ident = dataclasses.replace(ident, subject=f"{get('iss') or ''}|{sub}" if sub else "")
    return ident
