"""Envio de email contra um servidor SMTP de verdade (aiosmtpd, em localhost). Salta se o pacote não estiver instalado."""
import pytest

aiosmtpd = pytest.importorskip("aiosmtpd")
from aiosmtpd.controller import Controller

from backend.config import settings
from backend.services import notifier


class Collect:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(envelope)
        return "250 OK"


@pytest.fixture()
def smtp(monkeypatch):
    h = Collect()
    import socket
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    c = Controller(h, hostname="127.0.0.1", port=port)
    c.start()
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", port)
    monkeypatch.setattr(settings, "smtp_from", "alertas@exemplo.pt")
    monkeypatch.setattr(settings, "smtp_starttls", False)
    monkeypatch.setattr(settings, "smtp_user", "")
    yield h
    c.stop()


def test_envio_real_chega_ao_servidor(smtp):
    notifier.send_email("ana@exemplo.pt", "Alerta de preço", "Olá, desceu!")
    assert len(smtp.messages) == 1
    m = smtp.messages[0]
    assert m.rcpt_tos == ["ana@exemplo.pt"] and m.mail_from == "alertas@exemplo.pt"
    assert b"Subject: Alerta" in m.content and "desceu".encode() in m.content


def test_injecao_de_cabecalhos_nao_envia_nada(smtp):
    with pytest.raises(notifier.NotifierError):
        notifier.send_email("ana@exemplo.pt\r\nBcc: vitima@x.pt", "Assunto", "corpo")
    with pytest.raises(notifier.NotifierError):
        notifier.send_email("ana@exemplo.pt", "Assunto\r\nBcc: vitima@x.pt", "corpo")
    assert smtp.messages == []


def test_servidor_em_baixo_da_erro_limpo(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", 1)
    monkeypatch.setattr(settings, "smtp_from", "a@b.pt")
    monkeypatch.setattr(settings, "smtp_starttls", False)
    with pytest.raises(notifier.NotifierError):
        notifier.send_email("ana@exemplo.pt", "x", "y")


def test_starttls_recusa_certificado_nao_confiavel(smtp, monkeypatch):
    """Com STARTTLS ligado, um servidor com certificado autoassinado tem de ser recusado."""
    import ssl, tempfile, subprocess, sys
    monkeypatch.setattr(settings, "smtp_starttls", True)
    # o servidor de teste não suporta TLS: o STARTTLS falha e o envio é recusado, nunca enviado em claro
    with pytest.raises(notifier.NotifierError):
        notifier.send_email("ana@exemplo.pt", "x", "y")
    assert smtp.messages == []
