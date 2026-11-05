import ssl

import httpx
import pytest

from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct
from backend.services import site_security as ss

CFG = {"base_url": "https://www.loja.pt", "extra_domains": ["cdn-loja.pt"]}
URL = "https://www.loja.pt/produto/1"


@pytest.fixture(autouse=True)
def rede_falsa(monkeypatch):
    """Por defeito: tudo OK. Cada teste muda só o que quer."""
    monkeypatch.setattr(ss, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(ss, "_tls_expiry_days", lambda host: 200)
    monkeypatch.setattr(ss, "_redirect_chain", lambda url: [url])
    monkeypatch.setattr(ss, "_blocked_domains", lambda: set())


def test_url_normal_passa_todas_as_camadas():
    r = ss.check_site(URL, CFG)
    assert r.level == ss.OK and r.ok
    assert r.checks_done == ["regras do endereço", "listas de domínios", "DNS", "certificado TLS", "redirecionamentos"]


def test_sem_live_so_faz_regras_locais(monkeypatch):
    def boom(*a):
        raise AssertionError("não devia usar a rede")
    monkeypatch.setattr(ss, "_resolve", boom)
    r = ss.check_site(URL, CFG, live=False)
    assert r.ok and "DNS" not in r.checks_done


def test_http_sem_https_bloqueia():
    assert ss.check_site("http://www.loja.pt/x", CFG).level == ss.BLOCK


def test_dominio_que_nao_e_da_loja_bloqueia():
    r = ss.check_site("https://loja-pt.evil.com/x", CFG)
    assert r.level == ss.BLOCK and any("não pertence" in p for p in r.problems)


def test_loja_desconhecida_avisa():
    r = ss.check_site(URL, None)
    assert r.level == ss.WARN and r.ok


def test_encurtador_e_lista_negra(monkeypatch):
    assert ss.check_site("https://bit.ly/abc", {"base_url": "https://bit.ly"}).level == ss.BLOCK
    monkeypatch.setattr(ss, "_blocked_domains", lambda: {"loja.pt"})
    assert ss.check_site(URL, CFG).level == ss.BLOCK


def test_tld_suspeito_avisa():
    r = ss.check_site("https://promo.tk/x", {"base_url": "https://promo.tk"})
    assert r.level == ss.WARN


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1"])
def test_ssrf_dominio_a_apontar_para_rede_interna(monkeypatch, ip):
    monkeypatch.setattr(ss, "_resolve", lambda host: [ip])
    r = ss.check_site(URL, CFG)
    assert r.level == ss.BLOCK and any("interno" in p for p in r.problems)


def test_um_ip_privado_entre_publicos_tambem_bloqueia(monkeypatch):
    monkeypatch.setattr(ss, "_resolve", lambda host: ["93.184.216.34", "10.0.0.1"])
    assert ss.check_site(URL, CFG).level == ss.BLOCK


def test_dns_falha(monkeypatch):
    def fail(host):
        raise OSError("nxdomain")
    monkeypatch.setattr(ss, "_resolve", fail)
    assert ss.check_site(URL, CFG).level == ss.BLOCK


def test_certificado_expirado_invalido_e_a_expirar(monkeypatch):
    monkeypatch.setattr(ss, "_tls_expiry_days", lambda h: -3)
    assert ss.check_site(URL, CFG).level == ss.BLOCK
    monkeypatch.setattr(ss, "_tls_expiry_days", lambda h: 5)
    assert ss.check_site(URL, CFG).level == ss.WARN

    def bad(host):
        raise ssl.SSLCertVerificationError("self signed")
    monkeypatch.setattr(ss, "_tls_expiry_days", bad)
    assert ss.check_site(URL, CFG).level == ss.BLOCK


def test_redirect_para_outro_dominio_bloqueia(monkeypatch):
    monkeypatch.setattr(ss, "_redirect_chain", lambda u: [u, "https://golpe.example/pagar"])
    r = ss.check_site(URL, CFG)
    assert r.level == ss.BLOCK and r.final_url == "https://golpe.example/pagar"


def test_redirect_para_http_bloqueia(monkeypatch):
    monkeypatch.setattr(ss, "_redirect_chain", lambda u: [u, "http://www.loja.pt/x"])
    assert ss.check_site(URL, CFG).level == ss.BLOCK


def test_redirect_dentro_do_dominio_ou_extra_domain_passa(monkeypatch):
    monkeypatch.setattr(ss, "_redirect_chain", lambda u: [u, "https://www.loja.pt/outra", "https://cdn-loja.pt/p"])
    assert ss.check_site(URL, CFG).level == ss.OK


def test_falha_a_seguir_redirects_so_avisa(monkeypatch):
    def fail(u):
        raise httpx.ConnectTimeout("lento")
    monkeypatch.setattr(ss, "_redirect_chain", fail)
    r = ss.check_site(URL, CFG)
    assert r.level == ss.WARN and r.ok


def test_url_vazio_ou_malformado():
    assert ss.check_site("", CFG).level == ss.BLOCK
    assert ss.check_site("https://[::1", CFG).level == ss.BLOCK


def test_is_public_ip():
    assert ss.is_public_ip("8.8.8.8")
    assert not any(ss.is_public_ip(i) for i in ["127.0.0.1", "10.1.1.1", "100.64.0.1", "224.0.0.1", "lixo"])


def _item(**kw):
    p = ProductResult(store="x", external_id="1", title="t", url=URL, price=100)
    base = dict(product=p, total_cost=100, shipping=0.0, warranty_months=36, vendor_risk="low")
    base.update(kw)
    return RankedProduct(**base)


def test_pre_order_limpo():
    assert ss.pre_order_checklist(_item(), CFG).level == ss.OK


def test_pre_order_avisa_de_tudo_o_que_falta():
    r = ss.pre_order_checklist(_item(shipping=None, taxes=12.5, warranty_months=None,
                                     vendor_risk="high", vendor_note="avaliação baixa"), CFG)
    assert r.level == ss.WARN and r.ok
    text = " ".join(r.warnings)
    for piece in ["Portes desconhecidos", "12.50", "Garantia desconhecida", "risco alto"]:
        assert piece in text


def test_pre_order_com_site_bloqueado_continua_bloqueado():
    r = ss.pre_order_checklist(_item(), {"base_url": "https://outra.pt"})
    assert r.level == ss.BLOCK
