"""Pesquisa mais específica: palavras inteiras, palavras exigidas também com números, sinónimos e acessórios à frente."""
from backend.agents.group2_search.aggregator import relevant
from backend.agents.group3_logic.relevance_rules import reason_for
from backend.agents.group3_logic.relevance_score import coverage
from backend.utils.term_match import singular, title_tokens, word_in


def test_palavra_inteira_e_nao_substring():
    assert not relevant("Gaming Chair Repair Kit Maxi", "air max")
    assert not relevant("Prato de sobremesa", "rato")
    assert relevant("Rato sem fios Logitech", "rato")


def test_palavras_exigidas_com_numero_de_modelo():
    assert relevant("Apple iPhone 15 Pro 256GB Titânio", "iphone 15 pro")
    assert not relevant("Apple iPhone 15 128GB Preto", "iphone 15 pro")
    assert not relevant("Samsung Galaxy S15 Ultra", "iphone 15")


def test_categoria_pode_faltar_com_modelo():
    assert relevant("MSI GeForce RTX 5060 Ventus 2X 8GB", "placa gráfica rtx 5060")


def test_numero_nao_casa_dentro_de_outro():
    assert not relevant("Ventoinha 50600 rpm", "ventoinha 5060")


def test_sinonimos_entre_linguas():
    assert relevant("Logitech G502 Hero Gaming Mouse", "rato logitech")
    assert relevant("Ratón inalámbrico Logitech M185", "rato logitech")
    assert relevant("Sony WH-1000XM5 Wireless Headphones", "auscultadores sony")
    assert not relevant("Sony PlayStation 5", "auscultadores sony")


def test_plurais_portugueses():
    assert singular("portateis") == singular("portatil")
    assert singular("televisoes") == singular("televisao")
    assert singular("monitores") == singular("monitor")
    assert word_in("portáteis", title_tokens("Portátil Lenovo IdeaPad"))


def test_palavras_descritivas_nao_sao_exigidas():
    assert relevant("Capacete Integral Shoei NXR2", "capacete novo barato")


def test_letras_coladas_a_numeros():
    assert relevant("Placa MSI RTX5060 8GB", "rtx 5060")


def test_acessorio_a_frente_e_rejeitado():
    assert reason_for("Capa Spigen Ultra Hybrid iPhone 15 Pro", "iphone 15 pro")
    assert reason_for("Película Vidro Temperado Samsung Galaxy S24", "samsung galaxy s24")
    assert reason_for("Spigen Capa iPhone 15", "iphone 15")


def test_acessorio_depois_do_artigo_fica():
    assert reason_for("Apple iPhone 15 Pro 256GB", "iphone 15 pro") is None
    assert reason_for("Portátil HP 15 com mochila", "portátil hp") is None


def test_acessorio_pedido_fica():
    assert reason_for("Capa Spigen iPhone 15", "capa iphone 15") is None
    assert reason_for("Suporte de Monitor Ergotron", "suporte monitor") is None


def test_cobertura_por_palavra_inteira():
    assert coverage("Office Chair Repair Kit", "nike air max") == 0
    assert coverage("Nike Air Max 90", "nike air max") == 1


def test_marca_antes_do_para_nao_esconde_o_acessorio():
    assert reason_for("Logitech Para o Logitech G502 LIGHTSPEED, patins de PTFE ultra-resistentes", "rato logitech")
    assert reason_for("Rato Logitech Para o rato Logitech MX Anywhere 2S, estojo de transporte", "rato logitech")
    assert reason_for("Logitech caso mx master IVBX Estojo Rígido de EVA para Mouse", "rato logitech")


def test_acessorio_entre_a_marca_e_o_artigo():
    assert reason_for("Logitech cabo usb mouse Novo cabo usb de mouse 2m", "rato logitech")


def test_ratos_verdadeiros_ficam():
    for t in ("Rato Logitech M90 1000DPI Preto", "Logitech M196 rato Universal Ambidestro Bluetooth",
              "Logitech G502 Hero Gaming Mouse", "Rato Logitech B100 Branco"):
        assert reason_for(t, "rato logitech") is None, t
    assert reason_for("Monitor 24 para escritório", "monitor 24") is None
    assert reason_for("Memória RAM para portátil", "memória RAM") is None
    assert reason_for("Mala Portátil para Monitor 24", "monitor 24")
