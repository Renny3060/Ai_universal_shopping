from backend.agents.group2_search.aggregator import HOME_SHARE, select_diverse

CFGS = {}
NAMES = []
for region, country, n in (("pt", "PT", 40), ("eu", "ES", 30), ("us", "US", 30), ("w", "CN", 10)):
    for i in range(n):
        key = f"{region}{i}"
        CFGS[key] = {"country": country}
        NAMES.append(key)


def regions_of(picked):
    out = {}
    for p in picked:
        key = "".join(c for c in p if c.isalpha())
        out[key] = out.get(key, 0) + 1
    return out


def test_repartido_por_regiao_com_fatia_maior_para_a_do_utilizador():
    picked = select_diverse(NAMES, 30, "PT", CFGS)
    r = regions_of(picked)
    assert len(picked) == 30
    assert r["pt"] == round(30 * HOME_SHARE)                      # 12: a região do utilizador
    assert r["pt"] > max(r["eu"], r["us"], r["w"])
    assert min(r["eu"], r["us"], r["w"]) >= 5 and r["eu"] + r["us"] + r["w"] == 18


def test_mantem_a_ordem_de_prioridade_dentro_da_regiao():
    picked = select_diverse(NAMES, 30, "PT", CFGS)
    pt = [p for p in picked if p.startswith("pt")]
    assert pt == [f"pt{i}" for i in range(len(pt))]


def test_sem_pais_reparte_por_igual():
    r = regions_of(select_diverse(NAMES, 24, None, CFGS))
    assert set(r.values()) == {6}


def test_limite_maior_que_o_total_devolve_tudo():
    assert select_diverse(NAMES[:5], 30, "PT", CFGS) == NAMES[:5]


def test_regiao_do_utilizador_sem_lojas_nao_bloqueia():
    only_us = [n for n in NAMES if n.startswith("us")]
    assert len(select_diverse(only_us, 10, "PT", CFGS)) == 10


def test_completa_com_as_regioes_que_sobram_quando_uma_acaba():
    small = [n for n in NAMES if n.startswith("w")] + [n for n in NAMES if n.startswith("us")]
    picked = select_diverse(small, 30, None, CFGS)
    assert len(picked) == 30 and sum(p.startswith("w") for p in picked) == 10
