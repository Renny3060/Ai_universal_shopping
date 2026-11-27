import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import LOCAL_OWNER, Favorite, FavoriteFolder, PriceHistory, Product, UserProfile
from backend.services import notifier as nt
from backend.services import search_log as sl
from backend.services.favorites import add_favorite
from backend.services.privacy import delete_user_data, export_user_data
from backend.services.profile import get_profile, update_profile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "frontend"))
import auth  # noqa: E402

ANA, BRUNO = "ana@exemplo.pt", "bruno@exemplo.pt"


# ---------- decisão de acesso ----------
def test_modo_local_entra_sempre_como_local():
    assert auth.resolve_identity(False, False) == auth.Identity(LOCAL_OWNER)
    assert auth.resolve_identity(False, True, "x@y.pt", True).owner == LOCAL_OWNER


def test_sem_login_nao_entra():
    d = auth.resolve_identity(True, False)
    assert d.owner is None and d.reason == auth.REASON_LOGIN


def test_entra_com_email_verificado_normalizado():
    d = auth.resolve_identity(True, True, "  Ana@Exemplo.PT ", True)
    assert d.owner == ANA and d.email == ANA


@pytest.mark.parametrize("verified", [False, None, "true", 1, "sim"])
def test_email_nao_verificado_ou_ambiguo_nao_entra(verified):
    d = auth.resolve_identity(True, True, ANA, verified)
    assert d.owner is None and d.reason == auth.REASON_UNVERIFIED                  # só o True explícito conta


@pytest.mark.parametrize("email", [None, "", "   ", "semarroba", "@x.pt", "x@", "a b@x.pt", "a@x.pt,b@y.pt", "a@x.pt;b@y.pt",
                                   "<a@x.pt>", 'a"@x.pt', "a@x.pt\nBcc: v@y.pt", "a@x.pt\r\nb@y.pt", 5, "x" * 260 + "@y.pt"])
def test_emails_invalidos_ou_perigosos_nao_entram(email):
    d = auth.resolve_identity(True, True, email, True)
    assert d.owner is None and d.reason == auth.REASON_NO_EMAIL


def test_beta_fechado_so_convidados():
    allowed = frozenset({ANA})
    assert auth.resolve_identity(True, True, ANA, True, allowed).owner == ANA
    d = auth.resolve_identity(True, True, BRUNO, True, allowed)
    assert d.owner is None and d.reason == auth.REASON_NOT_ALLOWED
    assert auth.resolve_identity(True, True, BRUNO, True, frozenset()).owner == BRUNO     # sem lista: aberto a contas verificadas


def test_ninguem_se_faz_passar_pelo_dono_local():
    d = auth.resolve_identity(True, True, "local", True)
    assert d.owner is None                                                                   # nem "local", nem nada sem "@" passa
    assert auth.resolve_identity(True, True, "LOCAL@x.pt", True).owner == "local@x.pt"        # mas "local@..." é só um email


def test_todas_as_razoes_tem_mensagem():
    for reason in (auth.REASON_LOGIN, auth.REASON_UNVERIFIED, auth.REASON_NOT_ALLOWED, auth.REASON_NO_EMAIL):
        assert len(auth.MESSAGES[reason]) > 20


# ---------- privacidade ----------
@pytest.fixture
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        cur = c.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([Product(store="pcdiga", external_id=f"p{i}", title=f"SSD {i}", url=f"https://x/{i}") for i in range(3)])
        s.commit()
        yield s


def _populate(db, owner, ext):
    update_profile(db, owner=owner, country="ES", postal_code="28001")
    add_favorite(db, "pcdiga", ext, "Geral", note="nota privada", target_price=40, owner=owner)
    sl.log_search(db, f"pesquisa de {owner}", 3, owner=owner)
    db.add(nt.AlertSent(owner=owner, favorite_id=1, kind="price_drop", price=10.0))
    db.commit()


def test_exportar_so_devolve_os_dados_do_dono(db):
    _populate(db, ANA, "p0")
    _populate(db, BRUNO, "p1")
    data = export_user_data(db, ANA)
    assert data["conta"] == ANA and data["perfil"]["pais"] == "ES" and data["perfil"]["codigo_postal"] == "28001"
    assert [f["titulo"] for f in data["favoritos"]] == ["SSD 0"] and data["favoritos"][0]["nota"] == "nota privada"
    assert [s["pesquisa"] for s in data["pesquisas"]] == [f"pesquisa de {ANA}"] and len(data["alertas_enviados"]) == 1
    text = json.dumps(data)
    assert BRUNO not in text and "SSD 1" not in text and "pesquisa de bruno" not in text            # nada do outro utilizador
    assert json.loads(text) == data                                                                    # serializável em JSON


def test_exportar_conta_sem_dados(db):
    d = export_user_data(db, "ninguem@x.pt")
    assert d["perfil"] is None and d["favoritos"] == [] and d["pesquisas"] == [] and d["pastas"] == []


def test_apagar_remove_tudo_do_dono_e_so_dele(db):
    _populate(db, ANA, "p0")
    _populate(db, BRUNO, "p1")
    counts = delete_user_data(db, ANA)
    assert counts == {"favoritos": 1, "pastas": 1, "pesquisas": 1, "alertas_enviados": 1, "perfil": 1}
    assert export_user_data(db, ANA)["perfil"] is None and export_user_data(db, ANA)["favoritos"] == []
    assert db.query(UserProfile).filter_by(owner=ANA).count() == 0 and db.query(FavoriteFolder).filter_by(owner=ANA).count() == 0
    b = export_user_data(db, BRUNO)                                                                    # o outro utilizador ficou intacto
    assert len(b["favoritos"]) == 1 and b["perfil"]["pais"] == "ES" and len(b["pesquisas"]) == 1
    assert db.query(Product).count() == 3                                                              # produtos públicos não se apagam
    assert delete_user_data(db, ANA) == {"favoritos": 0, "pastas": 0, "pesquisas": 0, "alertas_enviados": 0, "perfil": 0}   # repetir é seguro


def test_apagar_o_dono_local_nao_apaga_contas_de_outros(db):
    _populate(db, ANA, "p0")
    delete_user_data(db, LOCAL_OWNER)
    assert len(export_user_data(db, ANA)["favoritos"]) == 1


# ---------- alertas por email ----------
def _with_alert(db, owner, ext, price=30.0, opt_in=True):
    add_favorite(db, "pcdiga", ext, "Geral", target_price=50, owner=owner)
    prod = db.query(Product).filter_by(external_id=ext).one()
    db.add(PriceHistory(product_id=prod.id, price=price, total_cost=price, recorded_at=datetime.now(timezone.utc)))
    update_profile(db, owner=owner, prefs={"email_alerts": opt_in})
    db.commit()


class Outbox:
    def __init__(self):
        self.sent = []

    def __call__(self, to, subject, body):
        self.sent.append((to, subject, body))


def test_sem_consentimento_nao_envia_nada(db):
    _with_alert(db, ANA, "p0", opt_in=False)
    box = Outbox()
    assert nt.notify_owner(db, ANA, box) == 0 and box.sent == []
    assert get_profile(db, ANA).prefs.email_alerts is False                                           # por defeito: desligado


def test_envia_um_email_com_os_alertas_e_nao_repete(db):
    _with_alert(db, ANA, "p0")
    box = Outbox()
    assert nt.notify_owner(db, ANA, box) == 1
    to, subject, body = box.sent[0]
    assert to == ANA and "1 novidade" in subject and "SSD 0" in body and "https://x/0" in body and "Receber alertas por email" in body
    assert nt.notify_owner(db, ANA, box) == 0 and len(box.sent) == 1                                  # mesmo alerta, mesmo preço: não repete


def test_repete_depois_do_prazo_ou_se_o_preco_mudar(db):
    _with_alert(db, ANA, "p0", price=30.0)
    box = Outbox()
    now = datetime.now(timezone.utc)
    nt.notify_owner(db, ANA, box, now=now)
    assert nt.notify_owner(db, ANA, box, now=now + timedelta(days=nt.RESEND_AFTER_DAYS + 1)) == 1      # passou o prazo
    prod = db.query(Product).filter_by(external_id="p0").one()
    db.add(PriceHistory(product_id=prod.id, price=20.0, total_cost=20.0, recorded_at=now + timedelta(days=nt.RESEND_AFTER_DAYS + 2)))
    db.commit()
    assert nt.notify_owner(db, ANA, box, now=now + timedelta(days=nt.RESEND_AFTER_DAYS + 3)) >= 1       # preço novo: alerta novo


def test_falha_no_envio_nao_marca_como_enviado(db):
    _with_alert(db, ANA, "p0")

    def broken(to, subject, body):
        raise nt.NotifierError("SMTP caiu")
    with pytest.raises(nt.NotifierError):
        nt.notify_owner(db, ANA, broken)
    box = Outbox()
    assert nt.notify_owner(db, ANA, box) == 1                                                          # na próxima corrida ainda envia


def test_cada_utilizador_so_recebe_os_seus_alertas(db):
    _with_alert(db, ANA, "p0")
    _with_alert(db, BRUNO, "p1")
    box = Outbox()
    assert nt.notify_all(db, box) == {ANA: 1, BRUNO: 1}
    by_to = {t: b for t, _, b in box.sent}
    assert "SSD 0" in by_to[ANA] and "SSD 1" not in by_to[ANA] and "SSD 1" in by_to[BRUNO] and "SSD 0" not in by_to[BRUNO]


def test_um_erro_numa_conta_nao_para_as_outras(db):
    _with_alert(db, ANA, "p0")
    _with_alert(db, BRUNO, "p1")

    def flaky(to, subject, body):
        if to == ANA:
            raise nt.NotifierError("recusado")
    assert nt.notify_all(db, flaky) == {BRUNO: 1}


def test_erro_inesperado_numa_conta_nao_para_as_outras(db):
    _with_alert(db, ANA, "p0")
    _with_alert(db, BRUNO, "p1")

    def explodes(to, subject, body):
        if to == ANA:
            raise RuntimeError("bug qualquer")
    assert nt.notify_all(db, explodes) == {BRUNO: 1}


def test_dono_local_nunca_recebe_email(db):
    _with_alert(db, LOCAL_OWNER, "p0")
    box = Outbox()
    assert nt.notify_owner(db, LOCAL_OWNER, box) == 0 and box.sent == []


def test_smtp_por_configurar_levanta_erro_claro(monkeypatch):
    monkeypatch.setattr(nt.settings, "smtp_host", "")
    with pytest.raises(nt.NotifierError, match="SMTP"):
        nt.send_email("a@b.pt", "x", "y")


def test_envio_smtp_com_starttls_e_login(monkeypatch):
    log = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            log.append(("conn", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            log.append("tls")

        def login(self, u, p):
            log.append(("login", u))

        def send_message(self, m):
            log.append(("msg", m["To"], m["Subject"], m["From"]))
    monkeypatch.setattr(nt.smtplib, "SMTP", FakeSMTP)
    for k, v in dict(smtp_host="smtp.x.pt", smtp_port=587, smtp_user="u", smtp_password="p", smtp_from="Loja <no-reply@x.pt>", smtp_starttls=True).items():
        monkeypatch.setattr(nt.settings, k, v)
    nt.send_email("ana@x.pt", "Assunto", "Corpo")
    assert log == [("conn", "smtp.x.pt", 587), "tls", ("login", "u"), ("msg", "ana@x.pt", "Assunto", "Loja <no-reply@x.pt>")]
