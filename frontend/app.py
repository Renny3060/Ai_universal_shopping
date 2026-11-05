import asyncio
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Permite importar "backend" ao correr: streamlit run frontend\app.py
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))      # para importar ui.py

# O Playwright precisa deste tipo de event loop no Windows
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import pandas as pd
import streamlit as st

import auth
import ui
from backend.config import settings
from backend.db.init_db import ensure_schema
from backend.agents.group1_input.pipeline import LAST_RUN as G1_RUN, run_group1
from backend.agents.group1_input.profile_agent import load_user_context
from backend.agents.group1_input.request_parser import describe, finalize_request, parse_request
from backend.agents.group2_search.aggregator import NO_RESULTS, direct_search_url, search_all
from backend.agents.group2_search.stores import STORES
from backend.agents.group2_search.top_sites import (
    CATEGORIES as TOP_CATEGORIES, REGION_LABELS as TOP_REGIONS, filter_sites, in_app_status, load_top_sites, search_link, slugify,
)
from backend.agents.group3_logic.categories import category_hint, infer_wanted_category
from backend.agents.group3_logic.category_llm import LAST_RUN, classify_titles
from backend.agents.group3_logic.near_misses import MIN_RESULTS, near_misses
from backend.agents.group3_logic.pipeline import run_group3
from backend.agents.group3_logic.refine import apply_facts, gather_facts
from backend.agents.group3_logic.vertical_rules import detect_vertical
from backend.agents.group4_output.compare import MAX_ITEMS, MIN_ITEMS, compare
from backend.agents.group4_output.filters import SORT_OPTIONS, FilterSpec, apply_filters, available_options, sort_items
from backend.agents.group4_output.ui_formatter import rejected_rows, rows_to_csv, to_rows
from backend.db.database import SessionLocal
from backend.services.alerts import check_alerts
from backend.services.favorites import (
    FavoriteError, add_favorite, favorite_histories, list_favorites, list_folders, remove_favorite, set_target_price,
)
from backend.services.price_context import contexts_for
from backend.services.price_refresh import refresh_favorites
from backend.services.limits import check_search, search_slot
from backend.services.privacy import delete_user_data, export_user_data
from backend.services.profile import ProfileError, get_profile, update_profile
from backend.services.search_log import log_search, purge_old, recent_searches
from backend.services.site_security import BLOCK, check_site, pre_order_checklist
from backend.services.store_overview import store_overview
from backend.services.system_status import cache_stats, clear_search_cache, ollama_status
from backend.utils.query_cleaning import clean_search_term

st.set_page_config(page_title="Universal Shopping: o preço certo, com portes", page_icon=str(Path(__file__).parent / "static" / "brand" / "logo-64.png"), layout="wide",
                   initial_sidebar_state="collapsed")

@st.cache_resource
def _startup() -> bool:
    """Uma vez por processo: esquema da base de dados e limpeza do histórico de pesquisas expirado (retenção)."""
    ensure_schema()
    with SessionLocal() as db:
        purge_old(db, settings.search_log_retention_days)
    return True


_problems = settings.production_problems()
if _problems:                                  # configuração insegura em produção: recusa arrancar em vez de expor dados
    st.error("Configuração de produção incompleta. O site não arranca até estar corrigida:")
    for _p in _problems:
        st.markdown(f"- {_p}")
    st.stop()
_startup()

_base_path = (st.get_option("server.baseUrlPath") or "").strip("/")
_font_base = f"/{_base_path}/app/static/fonts" if _base_path else ui.DEFAULT_FONT_BASE
st.markdown(f"<style>{ui.build_css(_font_base)}</style>", unsafe_allow_html=True)
_ident = auth.current_identity()
if _ident.owner is None:
    st.markdown(ui.top_html(len(STORES)), unsafe_allow_html=True)
    with st.container(key="hero"):
        st.markdown(ui.login_html(auth.MESSAGES.get(_ident.reason, auth.MESSAGES[auth.REASON_LOGIN])), unsafe_allow_html=True)
        if _ident.reason == auth.REASON_LOGIN:
            def _entrar():
                try:
                    st.login(*((settings.auth_provider,) if settings.auth_provider else ()))
                except Exception:              # noqa: BLE001 - credenciais por configurar em secrets.toml (o erro ocorre no callback)
                    st.session_state["_login_indisponivel"] = True

            st.button("Entrar com a minha conta", type="primary", on_click=_entrar)
            if st.session_state.pop("_login_indisponivel", False):
                st.error("O início de sessão ainda não está configurado neste servidor. "
                         "Quem administra: preencher `secrets.toml` (ver DEPLOY.md, secção 4).")
        else:
            st.button("Terminar sessão e tentar com outra conta", on_click=st.logout)
    st.markdown(ui.footer_html(settings.site_base_url, settings.operator_name, settings.contact_email), unsafe_allow_html=True)
    st.stop()
OWNER = _ident.owner                           # dono dos dados nesta sessão: "local" em modo local, o email verificado em produção

EXAMPLES = ["RTX 5060 até 500 €", "Elden Ring", "Portátil gaming até 1200 €", "Capacete de moto"]
PAGE_SIZE = 12


# ---------- Funções de apoio ----------
def _pick_example(text: str) -> None:
    """Atalho (exemplo ou pesquisa recente): preenche o pedido e lança a pesquisa."""
    st.session_state["query"] = text
    st.session_state["_go"] = True


def _card_key(item) -> str:
    return hashlib.md5(item.product.url.encode()).hexdigest()[:12]


def _clear_selection() -> None:
    for k in [k for k in st.session_state if str(k).startswith("cmp-")]:
        st.session_state[k] = False


def _set_target(fav_id: int) -> None:
    value = st.session_state.get(f"t-{fav_id}", 0.0)
    try:
        with SessionLocal() as db:
            set_target_price(db, fav_id, value or None, owner=OWNER)
        st.session_state["fav_msg"] = ("success", "Preço-alvo atualizado.")
    except FavoriteError as e:
        st.session_state["fav_msg"] = ("error", str(e))


def _remove_fav(fav_id: int) -> None:
    with SessionLocal() as db:
        remove_favorite(db, fav_id, owner=OWNER)
    st.session_state["fav_msg"] = ("success", "Removido dos favoritos.")


def _clear_cache() -> None:
    with SessionLocal() as db:
        n = clear_search_cache(db)
    st.session_state["toast"] = f"Cache limpa ({n} pesquisas guardadas)."


def render_tray(selected_items: list) -> None:
    """Bandeja de seleção: verificar a loja, guardar nos favoritos (1 artigo) ou comparar (2 a 6)."""
    if not selected_items:
        st.caption("Marca «Comparar ou guardar» num artigo para o guardar ou verificar a loja, ou em 2 a 6 para os comparar.")
        return
    with st.container(key="tray"):
        head, clear = st.columns([4, 1])
        head.markdown(f"**{len(selected_items)} {'artigo selecionado' if len(selected_items) == 1 else 'artigos selecionados'}**")
        clear.button("Limpar seleção", key="clear_sel", on_click=_clear_selection, width="stretch")

        if len(selected_items) > MAX_ITEMS:
            st.warning(f"Máximo de {MAX_ITEMS} artigos para comparar. Desmarca alguns.")
            return

        if len(selected_items) >= MIN_ITEMS:
            cmp = compare(selected_items)
            st.success(cmp.verdict)
            with st.expander("Tabela de comparação e notas"):
                for n in cmp.notes:
                    st.caption(f"ℹ️ {n}")
                # Tudo em texto: cada linha mistura números e texto e o Arrow (tabelas do Streamlit) não aceita colunas mistas.
                df = pd.DataFrame(cmp.rows).drop(columns=["Link"], errors="ignore")
                seen: dict = {}                       # dois artigos da mesma loja geravam colunas repetidas: "loja", "loja (2)"...
                labels = []
                for loja in df["Loja"].astype(str):
                    seen[loja] = seen.get(loja, 0) + 1
                    labels.append(loja if seen[loja] == 1 else f"{loja} ({seen[loja]})")
                df["Loja"] = labels
                df = df.set_index("Loja").T
                st.dataframe(df.map(lambda v: "—" if v is None or v != v or v == "" else str(v)), width="stretch")
            return

        chosen_item = selected_items[0]
        chosen = chosen_item.product
        st.caption(chosen.title)
        s1, s2 = st.columns(2)
        for col, label, mode in ((s1, "🔒 Verificar e abrir a loja", "open"), (s2, "🛒 Verificar antes de encomendar", "order")):
            if col.button(label, key=f"sec_{mode}", width="stretch"):
                cfg = STORES.get(chosen.store)
                with st.spinner("A verificar o site..."):
                    chk = check_site(chosen.url, cfg) if mode == "open" else pre_order_checklist(chosen_item, cfg)
                if chk.level == BLOCK:
                    st.error("Bloqueado: " + "; ".join(chk.problems))
                else:
                    for w in chk.warnings:
                        st.warning(w)
                    st.success("Verificações feitas: " + ", ".join(chk.checks_done))
                    st.link_button("Abrir no site da loja", chk.final_url or chosen.url)

        with st.expander("Guardar nos favoritos"):
            with SessionLocal() as db:
                folder_names = [f.name for f in list_folders(db, OWNER)] or ["Geral"]
            c1, c2, c3 = st.columns(3)
            folder = c1.selectbox("Pasta", folder_names, key="fav_folder")
            new_folder = c2.text_input("Ou cria uma pasta nova", key="fav_new_folder")
            target = c3.number_input("Preço-alvo (€, 0 = sem alvo)", min_value=0.0, value=0.0, step=10.0, key="fav_target")
            note = st.text_input("Nota (opcional)", key="fav_note")
            if st.button("⭐ Guardar nos favoritos", type="primary"):
                try:
                    with SessionLocal() as db:
                        add_favorite(db, chosen.store, chosen.external_id, folder_name=new_folder.strip() or folder, owner=OWNER,
                                     note=note.strip() or None, target_price=target or None)
                    st.success("Guardado nos favoritos.")
                except FavoriteError as e:
                    st.error(str(e))


# ---------- Barra lateral: perfil, definições e estado ----------
user = load_user_context(OWNER)
with st.sidebar:
    st.header("Perfil")
    st.write(f"País: **{user.country}** · Moeda: **{user.currency}**")
    with st.expander("Editar perfil"):
        with SessionLocal() as _db:
            prof = get_profile(_db, OWNER)
            _db.commit()
        with st.form("profile_form"):
            p_name = st.text_input("Nome", prof.name)
            c1, c2 = st.columns(2)
            p_country = c1.text_input("País (2 letras)", prof.country)
            p_currency = c2.text_input("Moeda (3 letras)", prof.currency)
            p_postal = st.text_input("Código postal", prof.postal_code or "")
            p_regions = st.multiselect("Regiões de lojas (vazio = todas)", ["PT", "EU", "US", "WORLD"],
                                       default=prof.prefs.regions, placeholder="Todas")
            p_conds = st.multiselect("Estados preferidos (vazio = todos)", ["new", "refurbished", "used"],
                                     default=prof.prefs.preferred_conditions, placeholder="Todos")
            d1, d2 = st.columns(2)
            p_days = d1.number_input("Entrega máx. (dias, 0 = sem limite)", 0, 120, prof.prefs.max_delivery_days or 0)
            p_warr = d2.number_input("Garantia mín. (meses, 0 = sem)", 0, 120, prof.prefs.min_warranty_months or 0)
            p_email = st.checkbox("Receber alertas de preço por email", value=prof.prefs.email_alerts, disabled="@" not in OWNER,
                                  help="Só enviamos email se ativares isto. Podes desativar quando quiseres."
                                  if "@" in OWNER else "Disponível quando entras com uma conta.")
            if st.form_submit_button("Guardar perfil"):
                try:
                    with SessionLocal() as _db:
                        update_profile(
                            _db, owner=OWNER, name=p_name, country=p_country, currency=p_currency, postal_code=p_postal or None,
                            prefs={"regions": p_regions, "preferred_conditions": p_conds,
                                   "max_delivery_days": p_days or None, "min_warranty_months": p_warr or None,
                                   "email_alerts": bool(p_email and "@" in OWNER)},
                        )
                    st.success("Perfil guardado.")
                    st.rerun()
                except ProfileError as e:
                    st.error(str(e))
    excluded = st.multiselect(
        f"Lojas a excluir ({len(STORES)} disponíveis)",
        list(STORES),
        format_func=lambda s: f"{s} · {'/'.join(STORES[s].get('verticals') or ['todas'])}",
        default=[s for s in user.excluded_stores if s in STORES],
        placeholder="Nenhuma",
    )
    if set(excluded) != set(user.excluded_stores):
        with SessionLocal() as _db:
            update_profile(_db, owner=OWNER, excluded_stores=list(excluded))

    use_cache = st.checkbox("Usar cache (mais rápido)", value=True)
    vertical_choice = st.selectbox("Tipo de pesquisa", ["Automático", "Todas as lojas", "tech", "general", "cars", "moto"])
    store_box = st.container()      # preenchida no fim do script, com o resultado da pesquisa atual

    st.divider()
    if settings.auth_required:
        st.caption(f"Sessão iniciada: {OWNER}")
        st.button("Terminar sessão", on_click=st.logout, width="stretch")
    with st.expander("Os meus dados"):
        st.caption("Tens direito a receber uma cópia dos teus dados e a apagá-los.")
        with SessionLocal() as _db:
            _export = json.dumps(export_user_data(_db, OWNER), ensure_ascii=False, indent=2)
        st.download_button("Exportar os meus dados (JSON)", data=_export.encode("utf-8"), file_name="os-meus-dados.json",
                           mime="application/json", width="stretch")
        _confirm = st.checkbox("Quero apagar a minha conta e todos os meus dados (não se pode desfazer)", key="confirm_delete")
        if st.button("Apagar a minha conta", disabled=not _confirm, width="stretch"):
            with SessionLocal() as _db:
                _gone = delete_user_data(_db, OWNER)
            st.session_state.clear()
            st.session_state["deleted_msg"] = f"Conta apagada ({_gone['favoritos']} favoritos, {_gone['pesquisas']} pesquisas)."
            if settings.auth_required:
                st.logout()
            else:
                st.rerun()
    st.subheader("Estado do sistema")
    _ol = ollama_status()
    st.markdown(ui.status_line_html("IA local (Ollama)", _ol.online and _ol.model_ready, _ol.detail), unsafe_allow_html=True)
    with SessionLocal() as _db:
        _cs = cache_stats(_db)
    st.markdown(ui.status_line_html(f"{len(STORES)} lojas ligadas", True,
                                    f"{_cs['products']} produtos e {_cs['price_points']} preços guardados neste computador"),
                unsafe_allow_html=True)
    st.button(f"Limpar cache de pesquisas ({_cs['entries']})", on_click=_clear_cache, width="stretch")
    if "toast" in st.session_state:
        st.toast(st.session_state.pop("toast"))

_n_stores = len(STORES)
_n_countries = len({(c.get("country") or "").upper() for c in STORES.values() if c.get("country")})
st.markdown(ui.top_html(_n_stores), unsafe_allow_html=True)
tab_search, tab_top, tab_fav = st.tabs(["Pesquisar", "Maiores lojas", "Favoritos"])

# =====================================================================
# Separador: Pesquisa
# =====================================================================
with tab_search:
    with st.container(key="hero"):
        st.markdown(ui.hero_html(_n_stores, _n_countries), unsafe_allow_html=True)
        with st.form("search_form", border=False):
            text = st.text_area("O que procuras?", key="query", height=90, label_visibility="collapsed",
                                placeholder="Descreve o que queres: nome, especificações, orçamento, estado... sem limite de texto")
            submitted = st.form_submit_button("Pesquisar", type="primary", width="stretch")
        with st.container(key="chips"):
            for _col, _ex in zip(st.columns(len(EXAMPLES)), EXAMPLES):
                _col.button(_ex, key=f"ex-{_ex}", on_click=_pick_example, args=(_ex,))
        with SessionLocal() as _db:
            _recent = [q for q in recent_searches(_db, 5, owner=OWNER) if q not in EXAMPLES]
        if _recent:
            st.markdown('<div class="uas-recents-label">Pesquisas recentes</div>', unsafe_allow_html=True)
            with st.container(key="recents"):
                for _col, _q in zip(st.columns(len(_recent)), _recent):
                    _col.button(_q, key=f"rc-{hashlib.md5(_q.encode()).hexdigest()[:8]}", on_click=_pick_example, args=(_q,))
    go = submitted or st.session_state.pop("_go", False)

    def run_search_ui(text: str) -> None:
        st.session_state["search_id"] = time.time()
        st.session_state["facts"] = {}          # factos de páginas de produtos são da pesquisa anterior
        st.session_state["facts_errors"] = {}
        status = st.status("A pesquisar nas lojas...", expanded=True)
        bar = status.progress(0.0, text="A preparar o pedido...")
        feed = status.empty()
        seen_lines: list[str] = []

        def on_progress(store: str, n_items: int, error: str | None, done: int, total: int) -> None:
            """Chamada a cada loja que termina (na thread do script, por isso pode atualizar a interface)."""
            bar.progress(done / max(total, 1), text=f"{done}/{total} lojas")
            mark = f"{n_items} artigos" if n_items else ("sem resultados" if error == NO_RESULTS else "falhou")
            seen_lines.append(f"{'✅' if n_items else '➖'} {store}: {mark}")
            feed.markdown("\n\n".join(seen_lines[-8:]))

        with ThreadPoolExecutor(max_workers=1) as pool:
            g1_future = pool.submit(run_group1, text)     # LLM em paralelo com o scraping
            req = parse_request(text)     # regras instantâneas: termo, orçamento, estado, marca...
            term = req.term
            eq = None
            if req.needs_llm_term:
                eq = g1_future.result()
                term = clean_search_term(" ".join(eq.query.keywords[:3])) or term
            hint = category_hint(term, text)
            if vertical_choice == "Automático":
                vertical = detect_vertical(text)
            elif vertical_choice == "Todas as lojas":
                vertical = None
            else:
                vertical = vertical_choice
            results, errors = search_all(term, excluded=excluded, use_cache=use_cache, hint=hint, vertical=vertical,
                                         regions=user.regions or None, home_country=user.country, on_progress=on_progress)
            bar.progress(1.0, text="Lojas concluídas; a validar os resultados...")
            eq = eq or g1_future.result()
            req, specs = finalize_request(req, eq)
        if infer_wanted_category(term):
            budget_max = req.max_budget
            titles = [r.title for r in sorted(results, key=lambda r: r.price) if not (budget_max and r.price > budget_max)]
            classify_titles(titles)
        status.update(label=f"Pesquisa concluída: {len(results)} artigos encontrados", state="complete", expanded=False)
        with SessionLocal() as _db:
            log_search(_db, text, len(results), owner=OWNER)
        st.session_state["search"] = {
            "eq": eq, "request": req, "specs": specs, "term": term, "results": results, "errors": errors,
            "llm_failed": G1_RUN["llm_failed"], "vertical": vertical, "query": text,
        }

    if go and text.strip():
        if len(text) > settings.max_query_chars:
            st.error(f"O pedido é demasiado longo (máximo {settings.max_query_chars} caracteres).")
        elif not (_decision := check_search(OWNER)).ok:
            st.warning(f"{_decision.reason} Tenta de novo daqui a {_decision.retry_after_s} segundos.")
        else:
            with search_slot() as _got:
                if not _got:
                    st.warning("O servidor está ocupado com outras pesquisas. Tenta de novo daqui a instantes.")
                else:
                    run_search_ui(text)

    # ---------- Resultados (re-ordenados sem voltar a pesquisar) ----------
    data = st.session_state.get("search")
    if not data:
        st.markdown(ui.values_html(), unsafe_allow_html=True)
    if data:
        eq, term = data["eq"], data["term"]
        req, specs = data["request"], data["specs"]
        sort_key = st.session_state.get("sort_key", "best_value")        # o seletor está na barra de ferramentas, mais abaixo
        # run_group3 é o passo mais pesado e não depende dos filtros: calcula-se uma vez por pesquisa/ordenação
        # e cada interação (filtro, página, caixa) só trabalha sobre uma cópia.
        g3_key = (st.session_state.get("search_id"), "cheapest" if sort_key == "cheapest" else "best_value", user.country)
        if st.session_state.get("g3_key") != g3_key:
            st.session_state["g3"] = run_group3(
                data["results"], wanted_text=term, max_budget=req.max_budget,
                specs=specs, sort=g3_key[1], vertical=data.get("vertical"), request=req, user_country=user.country,
            )
            st.session_state["g3_key"] = g3_key
        _base, rejected, wanted = st.session_state["g3"]
        ranked = [i.model_copy(deep=True) for i in _base]

        if data.get("llm_failed"):
            st.warning("Ollama indisponível: o pedido foi interpretado só por regras (orçamento, estado, marca e "
                       "requisitos numéricos); preferências mais subtis podem ter-se perdido.")
        if LAST_RUN.get("skipped_titles"):
            st.warning(f"{LAST_RUN['skipped_titles']} títulos ficaram sem classificação por LLM (limite de tempo): "
                       "podem aparecer artigos de outra categoria. Volta a pesquisar daqui a 5 minutos para completar.")
        if LAST_RUN["failed_titles"]:
            st.warning(f"{LAST_RUN['failed_titles']} títulos classificados só pelas regras (Ollama desligado?).")

        # Stock/portes reais já verificados nas páginas de produtos (botão abaixo): reaplicados a cada rerun
        for _i in ranked:
            _f = st.session_state.get("facts", {}).get(_i.product.url)
            if _f:
                apply_facts(_i, _f, STORES.get(_i.product.store, {}))

        # ---------- Filtros dinâmicos (Agente 19): não voltam a pesquisar ----------
        opts = available_options(ranked)
        total_found = len(ranked)
        budget = f"{req.max_budget:.0f} €" if req.max_budget else "sem limite"
        with st.expander("Filtros e interpretação do pedido", expanded=False):
            st.caption(f"{describe(req)} Termo pesquisado: **{term}**. Orçamento máximo: **{budget}**. "
                       f"Categoria: **{wanted or 'qualquer'}**. Tipo de pesquisa: {data.get('vertical') or 'todas as lojas'}.")
            f1, f2, f3 = st.columns(3)
            lo, hi = float(opts["min_total"]), float(opts["max_total"])
            price_range = f1.slider("Custo total (€)", lo, hi, (lo, hi)) if hi > lo else (lo, hi)
            f_stores = f2.multiselect("Lojas", opts["stores"], placeholder="Todas")
            f_conditions = f3.multiselect("Estado", opts["conditions"], placeholder="Todos")
            g1, g2, g3 = st.columns(3)
            f_countries = g1.multiselect("País de origem", opts["countries"], placeholder="Todos")
            f_text = g2.text_input("Palavras no título")
            f_score = g3.slider("Score mínimo", 0, 100, 0)
            h1, h2 = st.columns(2)
            only_own = h1.checkbox("Só vendidos pela própria loja")
            only_ship = h2.checkbox("Só com portes conhecidos")
            k1, k2, k3 = st.columns(3)
            f_regions = k1.multiselect("Região da loja", opts["regions"], default=[r for r in user.regions if r in opts["regions"]],
                                       placeholder="Todas")
            f_days = k2.number_input("Entrega máx. (dias, 0 = sem limite)", 0, 120, user.max_delivery_days or 0)
            f_warr = k3.number_input("Garantia mín. (meses, 0 = sem)", 0, 120, user.min_warranty_months or 0)
            no_risk = st.checkbox("Esconder vendedores de risco alto", value=True)
        ranked = apply_filters(ranked, FilterSpec(
            min_total=price_range[0] if hi > lo else None, max_total=price_range[1] if hi > lo else None,
            stores=f_stores, conditions=f_conditions, countries=f_countries,
            only_own_seller=only_own, only_known_shipping=only_ship, min_score=float(f_score), text=f_text,
            regions=f_regions, max_delivery_days=f_days or None, min_warranty_months=f_warr or None,
            exclude_high_risk_vendors=no_risk,
        ))
        ranked = sort_items(ranked, sort_key)
        hidden = total_found - len(ranked)

        if not ranked:
            st.warning("Sem resultados dentro dos teus critérios. Alarga os filtros ou vê os rejeitados mais abaixo.")
        else:
            rows = to_rows(ranked)
            st.markdown(ui.summary_html(len(ranked), len({i.product.store for i in ranked}), min(i.total_cost for i in ranked)),
                        unsafe_allow_html=True)
            if hidden:
                st.caption(f"{hidden} artigo(s) escondido(s) pelos filtros.")

            # ---------- Barra de ferramentas ----------
            _t1, _t2, _t3, _t4 = st.columns(4)
            _t1.selectbox("Ordenar por", list(SORT_OPTIONS), format_func=SORT_OPTIONS.get, key="sort_key")
            view = _t2.segmented_control("Vista", ["Cartões", "Tabela"], default="Cartões", key="view") or "Cartões"
            _t3.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
            _t3.download_button("Exportar para Excel (CSV)", data=rows_to_csv(rows).encode("utf-8-sig"),
                                file_name=f"{slugify(term) or 'pesquisa'}.csv", mime="text/csv", width="stretch")
            _t4.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
            if _t4.button("🔎 Confirmar stock e portes (10 primeiros)", width="stretch"):
                with st.spinner("A abrir as páginas dos produtos..."):
                    _found, _errs = gather_facts(ranked, STORES, top=10)
                st.session_state.setdefault("facts", {}).update(_found)
                st.session_state["facts_errors"] = _errs
                st.rerun()
            if st.session_state.get("facts"):
                st.caption(f"✔ {len(st.session_state['facts'])} páginas de produto verificadas "
                           f"({len(st.session_state.get('facts_errors', {}))} sem resposta).")

            if view == "Tabela":
                event = st.dataframe(
                    pd.DataFrame(rows), hide_index=True, on_select="rerun", selection_mode="multi-row", key="results_table",
                    column_config={
                        "Imagem": st.column_config.ImageColumn("Foto"),
                        "Link": st.column_config.LinkColumn("Ver", display_text="Abrir"),
                        "Total (€)": st.column_config.NumberColumn(format="%.2f €"),
                        "Preço (€)": st.column_config.NumberColumn(format="%.2f €"),
                        "Portes (€)": st.column_config.NumberColumn(format="%.2f €"),
                        "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%.0f"),
                    },
                )
                render_tray([ranked[k] for k in event.selection.rows if k < len(ranked)])
            else:
                # A bandeja fica ACIMA da grelha: a seleção vem do estado das caixas na interação anterior.
                render_tray([i for i in ranked if st.session_state.get(f"cmp-{_card_key(i)}")])

                _sig = (st.session_state.get("search_id"), sort_key, len(ranked), ranked[0].product.url)
                if st.session_state.get("shown_sig") != _sig:           # pesquisa, ordem ou filtros mudaram: volta à 1.ª página
                    st.session_state["shown_sig"], st.session_state["shown"] = _sig, PAGE_SIZE
                shown = min(st.session_state.get("shown", PAGE_SIZE), len(ranked))

                # Contexto de preço (histórico local) só para os cartões visíveis
                try:
                    with SessionLocal() as _db:
                        _ctx = contexts_for(_db, [(i.product.store, i.product.external_id, i.product.price) for i in ranked[:shown]])
                except Exception:                                      # noqa: BLE001 - o histórico é um extra: nunca pode partir a lista
                    _ctx = {}
                for _item, _row in zip(ranked[:shown], rows[:shown]):
                    _c = _ctx.get((_item.product.store, _item.product.external_id))
                    if _c and _c.label:
                        _row["Histórico"] = _c.label
                        _row["Histórico tom"] = "good" if _c.verdict in ("lowest", "below_avg") else "rose"

                badges = ui.pick_badges(rows)
                for start in range(0, shown, 4):                        # a grelha CSS reparte as colunas conforme a largura do ecrã
                    for col, item, row in zip(st.columns(4), ranked[start:shown][:4], rows[start:shown][:4]):
                        with col, st.container(key=f"card-{_card_key(item)}"):
                            st.markdown(ui.card_html(row, badges.get(row["Link"])), unsafe_allow_html=True)
                            st.checkbox("Comparar ou guardar", key=f"cmp-{_card_key(item)}")
                if shown < len(ranked):
                    st.button(f"Mostrar mais ({len(ranked) - shown} restantes)", width="stretch",
                              on_click=lambda: st.session_state.__setitem__("shown", shown + PAGE_SIZE))

            avisos = sorted({w for i in ranked for w in i.warnings})
            if avisos:
                with st.expander(f"Avisos sobre os resultados ({len(avisos)})"):
                    for w in avisos:
                        st.caption(f"⚠️ {w}")

        for loja, erro in data["errors"].items():
            if erro == NO_RESULTS:
                st.caption(f"Sem resultados em {loja}.")
            else:
                link = direct_search_url(loja, term)
                where = f" · [pesquisar diretamente no site]({link})" if link else ""
                st.warning(f"Não deu para ler {loja}: {erro}{where}")

        if len(ranked) < MIN_RESULTS and rejected:
            close = near_misses(rejected, wanted, req.max_budget, min_budget=req.min_budget)
            if close:
                st.info("Poucos resultados. Quase cumprem o pedido (só falham estado, marca ou orçamento mínimo):")
                st.dataframe(
                    pd.DataFrame([{"Preço (€)": r.product.price, "Loja": r.product.store, "Título": r.product.title,
                                   "Falha": r.reason, "Link": r.product.url} for r in close]),
                    hide_index=True, column_config={"Link": st.column_config.LinkColumn("Link", display_text="abrir")},
                )

        if rejected:
            with st.expander(f"Rejeitados ({len(rejected)})"):
                st.dataframe(pd.DataFrame(rejected_rows(rejected)), hide_index=True)

# =====================================================================
# Separador: Maiores lojas do mundo (ligação direta à pesquisa de cada uma)
# =====================================================================
with tab_top:
    _sites = load_top_sites()
    st.markdown("### As maiores lojas do mundo")
    st.write(f"{len(_sites)} lojas. Escreve o que procuras e abre a pesquisa diretamente em cada uma. As que já são lidas pela app "
             "mostram os resultados no separador Pesquisar; as outras (como a Amazon ou o Walmart, que bloqueiam leitura automática) "
             "abrem no site da própria loja.")
    _last = (st.session_state.get("search") or {}).get("term", "")
    _term = st.text_input("O que procuras?", value=_last, key="top_term", placeholder="Ex.: auscultadores bluetooth")
    _c1, _c2 = st.columns(2)
    _regions = _c1.multiselect("Região", list(TOP_REGIONS), format_func=TOP_REGIONS.get, key="top_regions", placeholder="Todas")
    _cats = _c2.multiselect("Categoria", [c for c in TOP_CATEGORIES if c != "ge"], format_func=TOP_CATEGORIES.get,
                            key="top_cats", placeholder="Todas")
    _shown = filter_sites(_sites, _regions, _cats)
    _items = [{"rank": s.rank, "name": s.name, "country": s.country, "category": s.category,
               "href": search_link(s, _term), "status": in_app_status(s, STORES)} for s in _shown]
    st.caption(f"{len(_items)} lojas" + (" · a pesquisa abre já com o teu termo" if _term.strip()
                                         else " · escreve um termo para abrir a pesquisa já preenchida"))
    st.markdown(ui.sites_grid_html(_items), unsafe_allow_html=True)
    st.caption("A seleção é aproximada (volume e tráfego) e os endereços de pesquisa vêm de memória: se uma pesquisa não abrir, "
               "a loja mudou o endereço; entra no site e pesquisa lá.")

# =====================================================================
# Separador: Favoritos (cartões, histórico de preço e alertas)
# =====================================================================
with tab_fav:
    with SessionLocal() as db:
        _folders = [f.name for f in list_folders(db, OWNER)]
        _alerts = check_alerts(db, owner=OWNER)
    _folder = st.segmented_control("Pasta", ["Todas"] + _folders, default="Todas", key="fav_filter", label_visibility="collapsed") or "Todas"
    with SessionLocal() as db:
        _favs = list_favorites(db, None if _folder == "Todas" else _folder, owner=OWNER)
        _hist = favorite_histories(db, [f.id for f in _favs])

    _kind, _msg = st.session_state.pop("fav_msg", (None, None))
    if _msg:
        (st.success if _kind == "success" else st.error)(_msg)

    if st.button("🔄 Atualizar preços agora", key="refresh_favs"):
        with st.spinner("A abrir a página de cada favorito..."):
            with SessionLocal() as _db:
                _r = refresh_favorites(_db, owner=OWNER)
        st.success(f"{_r['checked']} verificados · {_r['recorded']} preços novos · {len(_r['errors'])} sem leitura")
        for _u, _why in list(_r["errors"].items())[:5]:
            st.caption(f"⚠️ {_u}: {_why}")
        if _r["recorded"]:
            st.rerun()

    if _alerts:
        st.markdown("#### Alertas")
        for a in _alerts:
            line = f"**{a.title[:70].strip()}** ({a.store}): {a.message}"
            if a.kind == "suspicious_promo":
                st.warning("⚠️ " + line)
            elif a.kind == "target_reached":
                st.success("🎯 " + line)
            else:
                st.success("📉 " + line)

    if not _favs:
        st.info("Ainda não tens favoritos nesta pasta. Nos resultados, marca «Comparar ou guardar» num artigo e escolhe "
                "«Guardar nos favoritos»: passas a ver o histórico do preço e recebes um aviso quando chegar ao teu alvo.")
    else:
        st.markdown(ui.fav_summary_html(len(_favs), sum(f.last_price or 0 for f in _favs), sum(1 for f in _favs if f.below_target)),
                    unsafe_allow_html=True)
        for start in range(0, len(_favs), 4):
            for col, f in zip(st.columns(4), _favs[start:start + 4]):
                with col, st.container(key=f"card-fav-{f.id}"):
                    st.markdown(ui.fav_card_html(f.model_dump(), _hist.get(f.id)), unsafe_allow_html=True)
                    with st.popover("Gerir", width="stretch"):
                        st.number_input("Preço-alvo (€, 0 = sem alvo)", min_value=0.0, value=float(f.target_price or 0.0), step=5.0,
                                        key=f"t-{f.id}")
                        st.button("Guardar alvo", key=f"ts-{f.id}", on_click=_set_target, args=(f.id,), width="stretch")
                        st.button("Remover dos favoritos", key=f"rm-{f.id}", on_click=_remove_fav, args=(f.id,), width="stretch")
        st.caption("O preço atualiza-se quando voltas a pesquisar o artigo ou ao carregar em «Atualizar preços agora». "
                   "É o preço do artigo, sem portes.")

# ---------- Estado das lojas (barra lateral), com o resultado da última pesquisa ----------
_last = st.session_state.get("search") or {}
_counts: dict[str, int] = {}
for _r in _last.get("results", []):
    _counts[_r.store] = _counts.get(_r.store, 0) + 1
with store_box:
    with st.expander(f"Lojas disponíveis ({len(STORES)})"):
        st.dataframe(pd.DataFrame(store_overview(STORES, excluded, _counts, _last.get("errors"), NO_RESULTS)), hide_index=True)

st.markdown(ui.footer_html(settings.site_base_url, settings.operator_name, settings.contact_email), unsafe_allow_html=True)
