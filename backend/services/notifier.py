"""Alertas de preço por email. Só se o utilizador os ativou (opt-in no perfil) e há SMTP configurado.

Um email por utilizador e por execução, com os alertas novos. Para não repetir, cada alerta enviado fica registado
(`AlertSent`) e o mesmo tipo de alerta para o mesmo favorito ao mesmo preço não volta a ser enviado antes de RESEND_AFTER_DAYS.
O conteúdo não leva imagens nem ligações de rastreio."""
import logging
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Callable, Optional

from sqlalchemy import DateTime, Float, Integer, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.config import settings
from backend.db.database import Base
from backend.db.models import Favorite, UserProfile
from backend.services.alerts import Alert, check_alerts
from backend.services.profile import get_profile

logger = logging.getLogger(__name__)
RESEND_AFTER_DAYS = 7
PRICE_TOLERANCE = 0.01                     # o "mesmo preço" admite 1% de diferença


class NotifierError(Exception):
    """O email não pôde ser enviado (SMTP por configurar ou recusado)."""


class AlertSent(Base):
    __tablename__ = "alert_sent"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(String(255), index=True)
    favorite_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(30))
    price: Mapped[float] = mapped_column(Float)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


def smtp_configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_from)


def send_email(to: str, subject: str, body: str) -> None:
    """Envia um email de texto simples por SMTP (STARTTLS por defeito). Levanta NotifierError se falhar."""
    if not smtp_configured():
        raise NotifierError("SMTP não configurado (SMTP_HOST e SMTP_FROM).")
    msg = EmailMessage()
    try:
        msg["From"], msg["To"], msg["Subject"] = settings.smtp_from, to, subject      # quebras de linha => ValueError (injeção de cabeçalhos)
        msg.set_content(body)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as s:
            if settings.smtp_starttls:
                s.starttls(context=ssl.create_default_context())       # valida o certificado do servidor (sem isto qualquer um no caminho o lia)
            if settings.smtp_user:
                s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(msg)
    except (smtplib.SMTPException, OSError, ValueError) as e:     # ValueError: cabeçalhos inválidos (ex.: quebras de linha num email)
        raise NotifierError(f"Falha ao enviar email: {e}") from e


def purge_alert_log(db: Session, days: int = 90, now: Optional[datetime] = None) -> int:
    """Apaga o registo de alertas enviados com mais de `days` dias (já não serve para evitar repetições)."""
    from sqlalchemy import delete
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    n = db.execute(delete(AlertSent).where(AlertSent.sent_at < cutoff)).rowcount or 0
    db.commit()
    return n


def _already_sent(db: Session, owner: str, alert: Alert, now: datetime) -> bool:
    since = now - timedelta(days=RESEND_AFTER_DAYS)
    for row in db.scalars(select(AlertSent).where(AlertSent.owner == owner, AlertSent.favorite_id == alert.favorite_id,
                                                  AlertSent.kind == alert.kind, AlertSent.sent_at >= since)):
        if abs(row.price - alert.price) <= max(0.01, alert.price * PRICE_TOLERANCE):
            return True
    return False


def build_message(owner: str, alerts: list[tuple[Alert, str]]) -> tuple[str, str]:
    """(assunto, corpo) em português. `alerts` = [(alerta, url do artigo)]."""
    n = len(alerts)
    subject = f"Alerta de preço: {n} novidade{'s' if n != 1 else ''} nos teus favoritos"
    lines = ["Olá,", "", "Estas são as novidades nos artigos que guardaste:", ""]
    for a, url in alerts:
        lines += [f"- {a.title[:90]} ({a.store})", f"  {a.message}", f"  {url}", ""]
    lines += [
        "Os preços são os que a loja mostrava quando os lemos e não incluem portes. Confirma sempre na loja antes de comprar.",
        "",
        "Recebes este email porque ativaste os alertas no teu perfil. Para os desativar, abre a app, vai a Perfil e desmarca "
        "«Receber alertas por email».",
    ]
    if settings.site_base_url:
        lines.append(f"{settings.site_base_url.rstrip('/')}")
    return subject, "\n".join(lines)


def notify_owner(db: Session, owner: str, send: Callable[[str, str, str], None] = send_email,
                 now: Optional[datetime] = None) -> int:
    """Envia, se houver novidades e o utilizador o autorizou, UM email com os alertas novos. Devolve quantos alertas foram enviados."""
    if "@" not in owner:
        return 0
    if not get_profile(db, owner).prefs.email_alerts:           # consentimento: sem opt-in não se envia nada
        return 0
    now = now or datetime.now(timezone.utc)
    fresh = [a for a in check_alerts(db, owner=owner) if not _already_sent(db, owner, a, now)]
    if not fresh:
        return 0
    with_urls = []
    for a in fresh:
        fav = db.get(Favorite, a.favorite_id)
        with_urls.append((a, fav.product.url if fav is not None else ""))
    subject, body = build_message(owner, with_urls)
    send(owner, subject, body)                                   # se falhar levanta e NADA fica registado como enviado
    for a in fresh:
        db.add(AlertSent(owner=owner, favorite_id=a.favorite_id, kind=a.kind, price=a.price, sent_at=now))
    db.commit()
    return len(fresh)


def notify_all(db: Session, send: Callable[[str, str, str], None] = send_email, now: Optional[datetime] = None) -> dict[str, int]:
    """Percorre as contas com alertas por email ativos. Um erro numa conta não impede as outras."""
    sent: dict[str, int] = {}
    for owner in db.scalars(select(UserProfile.owner)).all():
        try:
            n = notify_owner(db, owner, send, now)
        except NotifierError:
            db.rollback()
            continue
        except Exception:                                 # noqa: BLE001  uma conta com dados estragados/BD ocupada não pára as restantes
            db.rollback()
            logger.exception("Falha a notificar uma conta (as outras seguem)")
            continue
        if n:
            sent[owner] = n
    return sent
