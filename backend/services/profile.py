"""Perfil persistente do utilizador (Agente 4): dados que não deviam ser escritos em cada pesquisa."""
import math
import re
from typing import Optional

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import settings
from backend.db.models import LOCAL_OWNER, UserProfile

VALID_CONDITIONS = {"new", "refurbished", "used"}
VALID_REGIONS = {"PT", "EU", "US", "WORLD"}
VALID_THEMES = {"dark", "light"}


class ProfileError(ValueError):
    pass


class ProfilePrefs(BaseModel):
    regions: list[str] = Field(default_factory=list)               # vazio = todas
    preferred_conditions: list[str] = Field(default_factory=list)  # vazio = todos
    max_delivery_days: Optional[int] = None
    min_warranty_months: Optional[int] = None
    default_max_budget: Optional[float] = None
    email_alerts: bool = False                # opt-in explícito: só se recebe email se o utilizador o ativar
    language: str = ""                        # "" = a do browser; pt, en ou es
    auth_sub: str = ""                        # identificador estável da conta no fornecedor de login (iss|sub); ver check_subject

    @field_validator("regions")
    @classmethod
    def _regions(cls, v: list[str]) -> list[str]:
        out = [r.strip().upper() for r in v]
        bad = [r for r in out if r not in VALID_REGIONS]
        if bad:
            raise ValueError(f"Região inválida: {', '.join(bad)} (válidas: {', '.join(sorted(VALID_REGIONS))}).")
        return out

    @field_validator("preferred_conditions")
    @classmethod
    def _conditions(cls, v: list[str]) -> list[str]:
        out = [c.strip().lower() for c in v]
        bad = [c for c in out if c not in VALID_CONDITIONS]
        if bad:
            raise ValueError(f"Estado inválido: {', '.join(bad)}.")
        return out

    @field_validator("language")
    @classmethod
    def _language(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("", "pt", "en", "es"):
            raise ValueError("Língua: pt, en ou es (ou vazio = a do browser).")
        return v

    @field_validator("max_delivery_days", "min_warranty_months")
    @classmethod
    def _non_negative_int(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v < 0:
            raise ValueError("Tem de ser 0 ou mais.")
        return v

    @field_validator("default_max_budget")
    @classmethod
    def _budget(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and (not math.isfinite(v) or v <= 0):          # NaN passava `<= 0`
            raise ValueError("O orçamento tem de ser maior que 0.")
        return v


class ProfileData(BaseModel):
    name: str = "Utilizador"
    country: str = "PT"
    currency: str = "EUR"
    postal_code: Optional[str] = None
    excluded_stores: list[str] = Field(default_factory=list)
    theme: str = "dark"
    prefs: ProfilePrefs = Field(default_factory=ProfilePrefs)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError("O nome tem de ter entre 1 e 100 caracteres.")
        return v

    @field_validator("country")
    @classmethod
    def _country(cls, v: str) -> str:
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", v):
            raise ValueError("País: código de 2 letras (ex.: PT).")
        return v

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", v):
            raise ValueError("Moeda: código de 3 letras (ex.: EUR).")
        return v

    @field_validator("postal_code")
    @classmethod
    def _postal(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9 \-]{2,10}", v):
            raise ValueError("Código postal inválido.")
        return v

    @field_validator("theme")
    @classmethod
    def _theme(cls, v: str) -> str:
        if v not in VALID_THEMES:
            raise ValueError("Tema: 'dark' ou 'light'.")
        return v

    @field_validator("excluded_stores")
    @classmethod
    def _excluded(cls, v: list[str]) -> list[str]:
        return sorted({s.strip() for s in v if s.strip()})


def _default_name(owner: str) -> str:
    return owner.split("@")[0][:100] if "@" in owner else "Utilizador"


def _row(db: Session, owner: str = LOCAL_OWNER) -> UserProfile:
    row = db.query(UserProfile).filter(UserProfile.owner == owner).first()
    if row is None:
        row = UserProfile(owner=owner, name=_default_name(owner), country=settings.default_country,
                          currency=settings.default_currency, excluded_stores=[], preferences={})
        try:
            with db.begin_nested():                       # SAVEPOINT: se outro pedido criou o perfil ao mesmo tempo, só isto recua
                db.add(row)
                db.flush()
        except IntegrityError:                            # UNIQUE(owner): usa o que o outro pedido criou
            row = db.query(UserProfile).filter(UserProfile.owner == owner).first()
            if row is None:
                raise
    return row


def check_subject(db: Session, owner: str, subject: str) -> bool:
    """O email pode passar a ser de outra pessoa (domínio expirado, conta recriada); o `sub` do fornecedor não. Na 1.ª entrada
    guarda-se; depois só entra quem tiver o mesmo. Sem `sub` (modo local, sem login) não há nada a verificar."""
    if not subject:
        return True
    row = _row(db, owner)
    prefs = dict(row.preferences or {})
    if not prefs.get("auth_sub"):
        prefs["auth_sub"] = subject
        row.preferences = prefs
        db.commit()
        return True
    return prefs["auth_sub"] == subject


def get_profile(db: Session, owner: str = LOCAL_OWNER) -> ProfileData:
    row = _row(db, owner)
    try:
        prefs = ProfilePrefs(**(row.preferences or {}))
    except ValueError:            # preferências corrompidas à mão: voltam ao padrão em vez de rebentar
        prefs = ProfilePrefs()
    return ProfileData(
        name=row.name, country=row.country, currency=row.currency, postal_code=row.postal_code,
        excluded_stores=list(row.excluded_stores or []), theme=row.theme, prefs=prefs,
    )


def save_profile(db: Session, data: ProfileData, owner: str = LOCAL_OWNER) -> ProfileData:
    """Grava o perfil inteiro deste dono. A validação já foi feita ao construir ProfileData."""
    row = _row(db, owner)
    row.name, row.country, row.currency = data.name, data.country, data.currency
    row.postal_code, row.theme = data.postal_code, data.theme
    row.excluded_stores = list(data.excluded_stores)
    prefs = data.prefs.model_dump()
    prefs["auth_sub"] = (row.preferences or {}).get("auth_sub", "")     # a ligação à conta do fornecedor nunca vem do cliente
    row.preferences = prefs
    db.commit()
    return get_profile(db, owner)


def update_profile(db: Session, *, owner: str = LOCAL_OWNER, **changes) -> ProfileData:
    """Atualização parcial: update_profile(db, country='ES', prefs={'max_delivery_days': 5})."""
    current = get_profile(db, owner).model_dump()
    prefs_change = changes.pop("prefs", None)
    if prefs_change is not None:
        prefs_change = {k: v for k, v in dict(prefs_change).items() if k != "auth_sub"}
    unknown = set(changes) - set(current)
    if unknown:
        raise ProfileError(f"Campos desconhecidos: {', '.join(sorted(unknown))}.")
    current.update(changes)
    if prefs_change is not None:
        current["prefs"] = {**current["prefs"], **prefs_change}
    try:
        data = ProfileData(**current)
    except ValueError as e:
        raise ProfileError(str(e)) from e
    return save_profile(db, data, owner)
