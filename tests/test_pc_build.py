"""Montar PC: factos a partir do título, compatibilidade entre peças e escolha da combinação compatível mais barata."""
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct
from backend.services.pc_build import (
    Candidate, best_build, candidates_from, check_build, explain_missing, extract_facts, part_term, search_parts,
    title_fits_slot, wanted_tokens,
)


def C(slot, title, total, stock=True):
    return Candidate(slot=slot, title=title, store="loja", url=f"https://x.pt/{slot}/{total}", price=total, total=total,
                     in_stock=stock, facts=extract_facts(slot, title))


def test_factos_dos_titulos():
    assert extract_facts("cpu", "AMD Ryzen 5 7600 AM5") == {"socket": "AM5"}
    f = extract_facts("motherboard", "ASUS PRIME B650M-A Micro-ATX AM5 DDR5")
    assert f == {"socket": "AM5", "ram_type": "DDR5", "form_factor": "mATX"}
    assert extract_facts("ram", "Corsair Vengeance 32GB (2x16GB) DDR5 6000MHz") == {"ram_type": "DDR5", "gb": 32}
    assert extract_facts("psu", "Fonte de Alimentação Corsair RM750e 750W 80+ Gold") == {"watts": 750}
    assert extract_facts("gpu", "Placa Gráfica MSI GeForce RTX 4060 Ventus") == {"min_psu": 550}
    assert extract_facts("case", "Caixa NZXT H510 Mid Tower ATX")["forms"] == {"ITX", "mATX", "ATX"}
    assert extract_facts("case", "Caixa Mini-ITX Cooler Master NR200")["forms"] == {"ITX"}
    assert extract_facts("case", "Caixa Micro-ATX Mini-ITX Aerocool")["forms"] == {"ITX", "mATX"}
    assert extract_facts("cooler", "Cooler Arctic Freezer 34 AM4 AM5 LGA1700")["sockets"] == {"AM4", "AM5", "LGA1700"}
    assert extract_facts("case", "Caixa sem indicação") == {}


def test_combinacao_compativel():
    sel = {"cpu": C("cpu", "Ryzen 5 7600 AM5", 200), "motherboard": C("motherboard", "MSI B650 ATX AM5 DDR5", 150),
           "ram": C("ram", "Kit 32GB DDR5 6000MHz", 100), "gpu": C("gpu", "RTX 4060", 300),
           "psu": C("psu", "Fonte 650W", 70), "case": C("case", "Caixa ATX Mid Tower", 60)}
    issues, warnings = check_build(sel)
    assert issues == [] and warnings == []


def test_problemas_detetados():
    base = {"cpu": C("cpu", "Ryzen 5 7600 AM5", 200)}
    assert any("incompatível" in i for i in check_build({**base, "motherboard": C("motherboard", "ASUS B550 AM4 ATX", 100)})[0])
    assert any("DDR4" in i for i in check_build({**base, "ram": C("ram", "16GB DDR4 3200MHz", 50)})[0])
    assert any("Fonte" in i for i in check_build({"gpu": C("gpu", "RTX 4070 Ti", 800), "psu": C("psu", "Fonte 500W", 50)})[0])
    assert any("não cabe" in i for i in check_build({"motherboard": C("motherboard", "Placa ATX B650 AM5", 150),
                                                     "case": C("case", "Caixa Mini-ITX", 60)})[0])
    assert any("Cooler" in i for i in check_build({**base, "cooler": C("cooler", "Cooler Intel LGA1700 1700", 30)})[0])


def test_desconhecido_gera_aviso_e_nao_problema():
    issues, warnings = check_build({"motherboard": C("motherboard", "Placa-mãe ASUS B650 AM5", 150),
                                    "case": C("case", "Caixa Gaming RGB", 60)})
    assert issues == [] and any("fator de forma" in w for w in warnings)


def test_best_build_escolhe_o_mais_barato_compativel():
    options = {
        "cpu": [C("cpu", "Ryzen 5 7600 AM5", 200)],
        # a mais barata é AM4: não encaixa; a seguinte encaixa
        "motherboard": [C("motherboard", "ASUS B550 AM4 ATX", 90), C("motherboard", "MSI B650 AM5 ATX DDR5", 150)],
        "ram": [C("ram", "16GB DDR4 3200MHz", 40), C("ram", "32GB DDR5 6000MHz", 110)],
    }
    b = best_build(options)
    assert b.compatible and b.total == 460
    assert b.selection["motherboard"].total == 150 and b.selection["ram"].total == 110


def test_best_build_sem_combinacao_compativel_lista_os_problemas():
    options = {"cpu": [C("cpu", "Ryzen 5 7600 AM5", 200)], "motherboard": [C("motherboard", "ASUS B550 AM4 ATX", 90)]}
    b = best_build(options)
    assert not b.compatible and b.issues


def test_best_build_orcamento_e_stock():
    options = {"cpu": [C("cpu", "Ryzen 5 7600 AM5", 200, stock=False), C("cpu", "Ryzen 5 7600 AM5 caixa", 230)]}
    b = best_build(options, budget=220)
    assert b.selection["cpu"].total == 230 and b.within_budget is False      # esgotado só entra se não houver outra
    assert best_build({"cpu": [C("cpu", "Ryzen 5 7600 AM5", 200, stock=False)]}).selection["cpu"].total == 200
    assert best_build({}) is None


def test_termo_da_peca_e_titulos_que_nao_sao_a_peca():
    assert part_term("psu", "650W") == "fonte de alimentação 650W"
    assert part_term("psu", "fonte 650W") == "fonte 650W"
    assert part_term("gpu", "RTX 4060") == "RTX 4060"
    assert title_fits_slot("case", "Caixa ATX Mid Tower") and not title_fits_slot("case", "Ventoinha de caixa 120mm")
    assert not title_fits_slot("case", "SSD 1TB")
    assert not title_fits_slot("cpu", "VRVR-Interruptor de embreagem elétrico, 2505658C91, Prostar LoneStar 8600 7700")


def _ranked(title, price, store="loja", stock=True):
    p = ProductResult(store=store, external_id=title[:6], title=title, price=price, url=f"https://x.pt/{title[:6]}", in_stock=stock)
    return RankedProduct(product=p, total_cost=price)


def test_search_parts_isola_falhas_e_filtra():
    def search(term):
        if "fonte" in term:
            raise RuntimeError("loja em baixo")
        if "caixa" in term:
            return [_ranked("Ventoinha para caixa 120mm", 5), _ranked("Caixa ATX Mid Tower", 60)]
        return [_ranked("Ryzen 5 7600 AM5", 200)]

    vistos = []
    wanted = {"cpu": "Ryzen 5 7600", "psu": "650W", "case": "ATX", "ram": "  "}
    out = search_parts(wanted, search, on_slot=lambda s, n: vistos.append((s, n)))
    assert set(out) == {"cpu", "psu", "case"}                 # ram vazia nem se pesquisa
    assert out["psu"] == [] and [c.title for c in out["case"]] == ["Caixa ATX Mid Tower"]
    assert explain_missing(wanted, out) == ["psu"]
    assert sorted(vistos) == [("case", 1), ("cpu", 1), ("psu", 0)]
    assert candidates_from("cpu", [_ranked("Ryzen", 0.0)]) == []


def test_titulos_que_nao_sao_a_peca_ficam_de_fora():
    ok = {
        "cpu": ["AMD Ryzen 5 7600 3.8GHz AM5", "Processador Intel Core i5-13400F LGA1700", "Intel Core Ultra 5 245K"],
        "motherboard": ["ASRock B650M-H/M.2+ AM5", "Placa-mãe ASUS PRIME Z790-P", "MSI MAG B550 TOMAHAWK"],
        "ram": ["Corsair Vengeance 32GB (2x16GB) DDR5 6000MHz", "Kingston Fury 16GB DDR4 3200MHz CL16"],
        "gpu": ["MSI GeForce RTX 4060 Ventus 2X 8GB", "Sapphire Pulse Radeon RX 7600 8GB", "Placa Gráfica ASUS Dual RTX 4070"],
        "ssd": ["Kingston NV2 1TB M.2 NVMe", "Samsung 870 EVO SSD 1TB SATA"],
        "psu": ["Fonte de Alimentação Corsair RM750e 750W", "Seasonic Focus 650W 80+ Gold PSU"],
    }
    for slot, titles in ok.items():
        for title in titles:
            assert title_fits_slot(slot, title), (slot, title)
    bad = {
        "cpu": ["Portátil ASUS Ryzen 5 7640HS 16GB", "Kit Ryzen 5 7600 + B650 + 32GB DDR5", "Cooler para Ryzen 5 AM5"],
        "motherboard": ["Portátil Lenovo i5 B760", "Suporte para placa-mãe", "Bateria CMOS"],
        "ram": ["Memória SODIMM 16GB DDR4 3200 portátil", "Portátil 16GB DDR5 SSD 512GB"],
        "gpu": ["Portátil Gaming MSI RTX 4060 16GB", "Suporte para placa gráfica RTX", "PC Gaming RTX 4060 Ryzen 5"],
        "ssd": ["Caixa externa para SSD M.2 NVMe", "SSD Externo Portátil 1TB USB-C", "Portátil 16GB SSD 512GB"],
        "psu": ["Carregador de portátil 65W", "Powerbank 20000mAh", "Estação de energia portátil 1000W"],
    }
    for slot, titles in bad.items():
        for title in titles:
            assert not title_fits_slot(slot, title), (slot, title)


def test_o_titulo_tem_de_conter_o_que_o_utilizador_escreveu():
    assert wanted_tokens("cpu", "Ryzen 5 7600") == ["ryzen", "7600"]
    assert wanted_tokens("ram", "32GB DDR5") == ["ddr5"]
    assert wanted_tokens("psu", "fonte 650W") == []
    ranked = [_ranked("A8-5500 A8-7600 Soquete FM2 CPU Processador", 10.0), _ranked("AMD Ryzen 5 7600 AM5 Processador", 180.0)]
    assert [c.title for c in candidates_from("cpu", ranked, wanted="Ryzen 5 7600")] == ["AMD Ryzen 5 7600 AM5 Processador"]
    # sem texto pedido não se exige nada para além de parecer a peça
    assert len(candidates_from("cpu", ranked)) == 2


def test_usados_so_entram_sem_alternativa_e_chipset_com_letra():
    novo = C("cpu", "Ryzen 5 7600 AM5", 230)
    usado = C("cpu", "Ryzen 5 7600 AM5 usado", 150)
    usado.condition = "used"
    assert best_build({"cpu": [usado, novo]}).selection["cpu"].total == 230
    assert best_build({"cpu": [usado]}).selection["cpu"].total == 150
    assert extract_facts("motherboard", "ASRock B650M-H/M.2+")["socket"] == "AM5"
    assert extract_facts("motherboard", "MSI MAG B550M MORTAR")["socket"] == "AM4"
    assert extract_facts("motherboard", "Gigabyte Z790 AORUS")["socket"] == "LGA1700"
