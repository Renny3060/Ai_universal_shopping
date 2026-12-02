import asyncio
import contextvars
import hashlib
import json
import logging
import sys
import threading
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
from backend.i18n import (
    COUNTRIES, CURRENCY_NAMES, LANGUAGES, convert_from_eur, country_name, default_currency_for, money, normalize_language,
    set_currency, set_language, symbol as currency_symbol, t, t_dyn,
)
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
from backend.services.pc_build import OPTIONAL_SLOTS, SLOT_EXAMPLES, SLOT_LABELS, SLOTS, best_build, explain_missing, search_parts
from backend.services.price_refresh import refresh_favorites
from backend.services.search_service import run_search
from backend.services.limits import check_action, check_search, search_slot
from backend.services.privacy import delete_user_data, export_user_data
from backend.services.profile import ProfileError, check_subject, get_profile, update_profile
from backend.services.search_log import log_search, purge_old, recent_searches
from backend.services.site_security import BLOCK, check_site, pre_order_checklist
from backend.services.store_overview import store_overview
from backend.services.system_status import cache_stats, clear_search_cache, ollama_status
from backend.utils.query_cleaning import clean_search_term

# Língua: a que a pessoa escolheu nesta sessão; senão a do perfil (mais abaixo); senão a do browser.
_browser_lang = normalize_language(getattr(getattr(st, "context", None), "locale", None))
set_language(st.session_state.get("ui_lang") or _browser_lang)

st.set_page_config(page_title=t("Universal Shopping: o preço certo, com portes"), page_icon=str(Path(__file__).parent / "static" / "brand" / "logo-64.png"),
                   layout="wide", initial_sidebar_state="collapsed")


def _on_language_change() -> None:
    """Seletor de língua: vale já nesta sessão e, com conta (ou em local), fica guardado no perfil."""
    code = normalize_language(st.session_state.get("ui_lang"))
    set_language(code)
    if _ident.owner:
        try:
            with SessionLocal() as _db:
                update_profile(_db, owner=_ident.owner, prefs={"language": code})
        except Exception:                                 # noqa: BLE001 - a língua nunca pode partir a página
            pass


def _language_picker(where) -> None:
    if not st.session_state.get("ui_lang"):                 # valor inicial só pelo estado da sessão (com `index=` o Streamlit avisa)
        st.session_state["ui_lang"] = _browser_lang
    where.selectbox(t("Língua"), list(LANGUAGES), format_func=LANGUAGES.get, key="ui_lang", on_change=_on_language_change)


@st.cache_resource
def _startup() -> bool:
    """Uma vez por processo: esquema da base de dados e limpeza do histórico de pesquisas expirado (retenção)."""
    ensure_schema()
    with SessionLocal() as db:
        purge_old(db, settings.search_log_retention_days)
    import logging
    for w in settings.production_warnings():                       # o operador vê-os nos registos do contentor
        logging.getLogger("uas.config").warning(w)
    return True


_problems = settings.production_problems() + settings.auth_secret_problems()
if _problems:                                  # configuração insegura em produção: recusa arrancar em vez de expor dados
    st.error(t("Configuração de produção incompleta. O site não arranca até estar corrigida:"))
    for _p in _problems:
        st.markdown(f"- {_p}")
    st.stop()
_startup()

_base_path = (st.get_option("server.baseUrlPath") or "").strip("/")
_font_base = f"/{_base_path}/app/static/fonts" if _base_path else ui.DEFAULT_FONT_BASE
st.markdown(f"<style>{ui.build_css(_font_base)}</style>", unsafe_allow_html=True)
_ident = auth.current_identity()
if _ident.owner is None:
    _language_picker(st.sidebar)
    st.markdown(ui.top_html(len(STORES)), unsafe_allow_html=True)
    with st.container(key="hero"):
        st.markdown(ui.login_html(auth.MESSAGES.get(_ident.reason, auth.MESSAGES[auth.REASON_LOGIN])), unsafe_allow_html=True)
        if _ident.reason == auth.REASON_LOGIN:
            def _entrar():
                try:
                    st.login(*((settings.auth_provider,) if settings.auth_provider else ()))
                except Exception:              # noqa: BLE001 - credenciais por configurar em secrets.toml (o erro ocorre no callback)
                    st.session_state["_login_indisponivel"] = True

            st.button(t("Entrar com a minha conta"), type="primary", on_click=_entrar)
            if st.session_state.pop("_login_indisponivel", False):
                st.error(t("O início de sessão ainda não está configurado neste servidor. "
                           "Quem administra: preencher `secrets.toml` (ver DEPLOY.md, secção 4)."))
        else:
            st.button(t("Terminar sessão e tentar com outra conta"), on_click=st.logout)
    st.markdown(ui.footer_html(settings.site_base_url, settings.operator_name, settings.contact_email), unsafe_allow_html=True)
    st.stop()
_bind = (st.get_option("server.address") or "").strip()
if not settings.auth_required and _bind not in ("", "127.0.0.1", "localhost", "::1"):
    st.error(t("Esta app só pode ficar acessível na rede com o início de sessão ativo (AUTH_REQUIRED=true): sem ele todos partilhariam os mesmos dados."))
    st.stop()
if settings.auth_required:
    with SessionLocal() as _db:
        _subject_ok = check_subject(_db, _ident.owner, _ident.subject)
    if not _subject_ok:
        st.error(t("Este email está associado a outra identidade do fornecedor de login. Contacta o administrador."))
        st.stop()
OWNER = _ident.owner                           # dono dos dados nesta sessão: "local" em modo local, o email verificado em produção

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


def _allowed(action: str) -> bool:
    """Ações caras da interface têm limite por conta (as lojas e o servidor não pagam o abuso de uma só pessoa)."""
    d = check_action(OWNER, action)
    if not d.ok:
        st.warning(t_dyn(d.reason) + " " + t("Tenta de novo daqui a {s} segundos.", s=d.retry_after_s))
    return d.ok


def _clear_cache() -> None:
    with SessionLocal() as db:
        n = clear_search_cache(db)
    st.session_state["toast"] = ("Cache limpa ({n} pesquisas guardadas).", n)


def render_tray(selected_items: list) -> None:
    """Bandeja de seleção: verificar a loja, guardar nos favoritos (1 artigo) ou comparar (2 a 6)."""
    if not selected_items:
        st.caption(t("Marca «Comparar ou guardar» num artigo para o guardar ou verificar a loja, ou em 2 a 6 para os comparar."))
        return
    with st.container(key="tray"):
        head, clear = st.columns([4, 1])
        head.markdown("**" + (t("1 artigo selecionado") if len(selected_items) == 1 else t("{n} artigos selecionados", n=len(selected_items))) + "**")
        clear.button(t("Limpar seleção"), key="clear_sel", on_click=_clear_selection, width="stretch")

        if len(selected_items) > MAX_ITEMS:
            st.warning(t("Máximo de {n} artigos para comparar. Desmarca alguns.", n=MAX_ITEMS))
            return

        if len(selected_items) >= MIN_ITEMS:
            cmp = compare(selected_items)
            st.success(cmp.verdict)
            with st.expander(t("Tabela de comparação e notas")):
                for n in cmp.notes:
                    st.caption(f"ℹ️ {n}")
                # Tudo em texto: cada linha mistura números e texto e o Arrow (tabelas do Streamlit) não aceita colunas mistas.
                df = pd.DataFrame(cmp.rows).drop(columns=["Link"], errors="ignore")
                for _k in ("Preço", "Portes", "Impostos", "Total"):                  # dinheiro na moeda de apresentação
                    if _k in df:
                        df[_k] = [money(v) if v is not None and v == v else None for v in df[_k]]
                df = df.rename(columns={c: t(c) for c in df.columns if c != "Loja"})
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
        st.caption(ui.md_escape(chosen.title))
        s1, s2 = st.columns(2)
        for col, label, mode in ((s1, t("Verificar e abrir a loja"), "open"), (s2, t("Verificar antes de encomendar"), "order")):
            if col.button(label, key=f"sec_{mode}", width="stretch") and _allowed("check"):
                cfg = STORES.get(chosen.store)
                with st.spinner(t("A verificar o site...")):
                    chk = check_site(chosen.url, cfg) if mode == "open" else pre_order_checklist(chosen_item, cfg)
                if chk.level == BLOCK:
                    st.error(t("Bloqueado: ") + "; ".join(t_dyn(x) for x in chk.problems))
                else:
                    for w in chk.warnings:
                        st.warning(t_dyn(w))
                    st.success(t("Verificações feitas: ") + ", ".join(t_dyn(x) for x in chk.checks_done))
                    st.link_button(t("Abrir no site da loja"), chk.final_url or chosen.url)

        with st.expander(t("Guardar nos favoritos")):
            with SessionLocal() as db:
                folder_names = [f.name for f in list_folders(db, OWNER)] or ["Geral"]
            c1, c2, c3 = st.columns(3)
            folder = c1.selectbox(t("Pasta"), folder_names, key="fav_folder")
            new_folder = c2.text_input(t("Ou cria uma pasta nova"), key="fav_new_folder")
            target = c3.number_input(t("Preço-alvo (€, 0 = sem alvo)"), min_value=0.0, value=0.0, step=10.0, key="fav_target")
            note = st.text_input(t("Nota (opcional)"), key="fav_note")
            if st.button(t("Guardar nos favoritos"), type="primary"):
                try:
                    with SessionLocal() as db:
                        add_favorite(db, chosen.store, chosen.external_id, folder_name=new_folder.strip() or folder, owner=OWNER,
                                     note=note.strip() or None, target_price=target or None)
                    st.success(t("Guardado nos favoritos."))
                except FavoriteError as e:
                    st.error(str(e))


# ---------- Barra lateral: perfil, definições e estado ----------
user = load_user_context(OWNER)
if not st.session_state.get("ui_lang") and user.language:            # sem escolha nesta sessão: vale a do perfil
    st.session_state["ui_lang"] = user.language
set_language(st.session_state.get("ui_lang") or _browser_lang)
set_currency(user.currency)
EXAMPLES = [t("RTX 5060 até 500 €"), "Elden Ring", t("Portátil gaming até 1200 €"), t("Capacete de moto")]
_RATE = convert_from_eur(1.0) or 1.0                                  # unidades da moeda de apresentação por 1 EUR
_CUR_SYM = currency_symbol()
with st.sidebar:
    _language_picker(st)
    st.header(t("Perfil"))
    st.write(t("País: **{pais}** · Moeda: **{moeda}**", pais=country_name(user.country), moeda=f"{user.currency} {_CUR_SYM}"))
    with st.expander(t("Editar perfil")):
        with SessionLocal() as _db:
            prof = get_profile(_db, OWNER)
            _db.commit()
        with st.form("profile_form"):
            p_name = st.text_input(t("Nome"), prof.name)
            c1, c2 = st.columns(2)
            _countries = sorted(set(COUNTRIES) | {prof.country}, key=lambda c: country_name(c).lower())
            p_country = c1.selectbox(t("País"), _countries, index=_countries.index(prof.country), format_func=country_name)
            _currencies = [""] + sorted(set(CURRENCY_NAMES) | {prof.currency})
            p_currency = c2.selectbox(
                t("Moeda"), _currencies, index=_currencies.index(prof.currency),
                format_func=lambda c: t("Automática (do país)") if not c else f"{c} · {CURRENCY_NAMES.get(c, c)}")
            p_postal = st.text_input(t("Código postal"), prof.postal_code or "")
            p_regions = st.multiselect(t("Regiões de lojas (vazio = todas)"), ["PT", "EU", "US", "WORLD"],
                                       default=prof.prefs.regions, placeholder=t("Todas"))
            p_conds = st.multiselect(t("Estados preferidos (vazio = todos)"), ["new", "refurbished", "used"],
                                     default=prof.prefs.preferred_conditions, placeholder=t("Todos"))
            d1, d2 = st.columns(2)
            p_days = d1.number_input(t("Entrega máx. (dias, 0 = sem limite)"), 0, 120, prof.prefs.max_delivery_days or 0)
            p_warr = d2.number_input(t("Garantia mín. (meses, 0 = sem)"), 0, 120, prof.prefs.min_warranty_months or 0)
            p_email = st.checkbox(t("Receber alertas de preço por email"), value=prof.prefs.email_alerts, disabled="@" not in OWNER,
                                  help=t("Só enviamos email se ativares isto. Podes desativar quando quiseres.")
                                  if "@" in OWNER else t("Disponível quando entras com uma conta."))
            if st.form_submit_button(t("Guardar perfil")):
                try:
                    with SessionLocal() as _db:
                        update_profile(
                            _db, owner=OWNER, name=p_name, country=p_country, currency=p_currency or default_currency_for(p_country),
                            postal_code=p_postal or None,
                            prefs={"regions": p_regions, "preferred_conditions": p_conds,
                                   "max_delivery_days": p_days or None, "min_warranty_months": p_warr or None,
                                   "email_alerts": bool(p_email and "@" in OWNER)},
                        )
                    st.success(t("Perfil guardado."))
                    st.rerun()
                except ProfileError as e:
                    st.error(str(e))
    excluded = st.multiselect(
        t("Lojas a excluir ({n} disponíveis)", n=len(STORES)),
        list(STORES),
        format_func=lambda s: f"{s} · {'/'.join(STORES[s].get('verticals') or [t('todas')])}",
        default=[s for s in user.excluded_stores if s in STORES],
        placeholder=t("Nenhuma"),
    )
    if set(excluded) != set(user.excluded_stores):
        with SessionLocal() as _db:
            update_profile(_db, owner=OWNER, excluded_stores=list(excluded))

    use_cache = st.checkbox(t("Usar cache (mais rápido)"), value=True) if not settings.auth_required else True    # em produção a cache é sempre usada: forçar scraping novo gastaria o orçamento das APIs de todos
    vertical_choice = st.selectbox(t("Tipo de pesquisa"), ["auto", "all", "tech", "general", "cars", "moto"],
                                   format_func=lambda v: {"auto": t("Automático"), "all": t("Todas as lojas")}.get(v, v))
    store_box = st.container()      # preenchida no fim do script, com o resultado da pesquisa atual

    st.divider()
    if settings.auth_required:
        st.caption(t("Sessão iniciada: {conta}", conta=OWNER))
        st.button(t("Terminar sessão"), on_click=st.logout, width="stretch")
    with st.expander(t("Os meus dados")):
        st.caption(t("Tens direito a receber uma cópia dos teus dados e a apagá-los."))
        with SessionLocal() as _db:
            _export = json.dumps(export_user_data(_db, OWNER), ensure_ascii=False, indent=2)
        st.download_button(t("Exportar os meus dados (JSON)"), data=_export.encode("utf-8"), file_name="os-meus-dados.json",
                           mime="application/json", width="stretch")
        _confirm = st.checkbox(t("Quero apagar a minha conta e todos os meus dados (não se pode desfazer)"), key="confirm_delete")
        if st.button(t("Apagar a minha conta"), disabled=not _confirm, width="stretch"):
            with SessionLocal() as _db:
                _gone = delete_user_data(_db, OWNER)
            st.session_state.clear()
            st.session_state["deleted_msg"] = ("Conta apagada ({fav} favoritos, {pes} pesquisas).", _gone["favoritos"], _gone["pesquisas"])
            if settings.auth_required:
                st.logout()
            else:
                st.rerun()
    st.subheader(t("Estado do sistema"))
    _ol = ollama_status()
    st.markdown(ui.status_line_html(t("IA local (Ollama)"), _ol.online and _ol.model_ready, _ol.detail), unsafe_allow_html=True)
    with SessionLocal() as _db:
        _cs = cache_stats(_db)
    st.markdown(ui.status_line_html(t("{n} lojas ligadas", n=len(STORES)), True,
                                    t("{p} produtos e {h} preços guardados neste computador", p=_cs["products"], h=_cs["price_points"])),
                unsafe_allow_html=True)
    if not settings.auth_required:                       # a cache é partilhada por todas as contas: só se limpa em modo local
        st.button(t("Limpar cache de pesquisas ({n})", n=_cs["entries"]), on_click=_clear_cache, width="stretch")
    if "toast" in st.session_state:
        _toast = st.session_state.pop("toast")
        st.toast(t(_toast[0], n=_toast[1]) if isinstance(_toast, tuple) else t(_toast))

if "deleted_msg" in st.session_state:
    _m = st.session_state.pop("deleted_msg")
    st.success(t(_m[0], fav=_m[1], pes=_m[2]))
_n_stores = len(STORES)
_n_countries = len({(c.get("country") or "").upper() for c in STORES.values() if c.get("country")})
st.markdown(ui.top_html(_n_stores), unsafe_allow_html=True)
tab_search, tab_top, tab_fav, tab_build = st.tabs([t("Pesquisar"), t("Maiores lojas"), t("Favoritos"), t("Montar PC")])

# =====================================================================
# Pesquisa numa thread própria: o Streamlit interrompe o script quando se mexe em qualquer widget (outro separador,
# filtros, favoritos). Se a pesquisa corresse no script, perdia-se. Na thread sobrevive; a interface só mostra o avanço.
# =====================================================================
class SearchJob:
    """Estado de uma pesquisa em curso. Só a thread escreve; o fragmento só lê."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.done = 0
        self.total = 0
        self.recent: list[tuple[str, int, str | None]] = []     # (loja, artigos, erro) das últimas lojas
        self.items: list = []                                   # artigos relevantes já chegados (streaming)
        self.stage = "stores"                                   # stores -> validating
        self.payload: dict | None = None
        self.error: str | None = None
        self.finished = False


def _run_search_job(job: SearchJob, text: str, *, excluded: list, use_cache: bool, vertical_choice: str,
                    regions: list | None, home_country: str, owner: str) -> None:
    """Corpo da pesquisa (thread). Não toca em `st.*`: isso só é permitido no script."""
    try:
        with search_slot() as got:
            if not got:
                job.error = "busy"
                return

            def on_progress(store: str, n_items: int, error: str | None, done: int, total: int) -> None:
                job.done, job.total = done, total
                job.recent = (job.recent + [(store, n_items, error)])[-3:]

            def on_items(store: str, items: list) -> None:
                job.items = job.items + items

            with ThreadPoolExecutor(max_workers=1) as pool:
                g1_future = pool.submit(run_group1, text)     # LLM em paralelo com o scraping
                req = parse_request(text)     # regras instantâneas: termo, orçamento, estado, marca...
                term = req.term
                eq = None
                if req.needs_llm_term:
                    eq = g1_future.result()
                    term = clean_search_term(" ".join(eq.query.keywords[:3])) or term
                hint = category_hint(term, text)
                if vertical_choice == "auto":
                    vertical = detect_vertical(text)
                elif vertical_choice == "all":
                    vertical = None
                else:
                    vertical = vertical_choice
                results, errors = search_all(term, excluded=excluded, use_cache=use_cache, hint=hint, vertical=vertical,
                                             regions=regions, home_country=home_country,
                                             on_progress=on_progress, on_items=on_items)
                job.stage = "validating"
                eq = eq or g1_future.result()
                req, specs = finalize_request(req, eq)
            if infer_wanted_category(term):
                budget_max = req.max_budget
                titles = [r.title for r in sorted(results, key=lambda r: r.price) if not (budget_max and r.price > budget_max)]
                classify_titles(titles)
            with SessionLocal() as _db:
                log_search(_db, text, len(results), owner=owner)
            job.payload = {
                "eq": eq, "request": req, "specs": specs, "term": term, "results": results, "errors": errors,
                "llm_failed": G1_RUN["llm_failed"], "vertical": vertical, "query": text,
            }
    except Exception:                    # noqa: BLE001 - uma falha numa loja/LLM/BD não pode deixar a página só com um traceback
        logging.getLogger("uas.search").exception("pesquisa falhou")
        job.error = "failed"
    finally:
        job.finished = True


class BuildJob:
    """Montagem de PC em curso (thread própria, como a pesquisa)."""

    def __init__(self, wanted: dict, budget: float | None) -> None:
        self.wanted = wanted
        self.budget = budget
        self.slots_done: dict[str, int] = {}                    # peça -> nº de opções encontradas
        self.result: dict | None = None
        self.error: str | None = None
        self.finished = False


def _run_build_job(job: BuildJob, *, excluded: list, use_cache: bool, regions: list | None, country: str) -> None:
    try:
        with search_slot() as got:
            if not got:
                job.error = "busy"
                return

            def search(term: str) -> list:
                return run_search(term, user_country=country, excluded=excluded, regions=regions, vertical="tech",
                                  use_cache=use_cache, sort="cheapest").ranked

            options = search_parts(job.wanted, search, workers=2, on_slot=lambda slot, n: job.slots_done.__setitem__(slot, n))
            job.result = {"wanted": job.wanted, "options": options, "build": best_build(options, job.budget),
                          "missing": explain_missing(job.wanted, options), "budget": job.budget}
    except Exception:                    # noqa: BLE001
        logging.getLogger("uas.build").exception("montagem de PC falhou")
        job.error = "failed"
    finally:
        job.finished = True


@st.fragment(run_every=1)
def _build_view() -> None:
    job = st.session_state.get("build_job")
    if job is None:
        return
    if job.finished:
        st.session_state.pop("build_job", None)
        if job.error:
            st.session_state["build_error"] = job.error
        else:
            st.session_state["build_result"] = job.result
        st.rerun()
        return
    wanted = [s for s in SLOTS if (job.wanted.get(s) or "").strip()]
    with st.status(t("A pesquisar as peças..."), expanded=True):
        st.progress(len(job.slots_done) / max(len(wanted), 1), text=t("{done}/{total} peças", done=len(job.slots_done), total=len(wanted)))
        st.caption(" · ".join(f"{t(SLOT_LABELS[s])}: {t('{n} opções', n=job.slots_done[s]) if job.slots_done[s] else t('sem opções')}"
                              for s in wanted if s in job.slots_done))


def _start_search_job(text: str) -> None:
    st.session_state["search_id"] = time.time()
    st.session_state["facts"] = {}          # factos de páginas de produtos são da pesquisa anterior
    st.session_state["facts_errors"] = {}
    job = SearchJob(text)
    st.session_state["job"] = job
    threading.Thread(
        target=contextvars.copy_context().run,
        args=(_run_search_job, job, text),
        kwargs=dict(excluded=list(excluded), use_cache=use_cache, vertical_choice=vertical_choice,
                    regions=user.regions or None, home_country=user.country, owner=OWNER),
        daemon=True, name="pesquisa",
    ).start()


@st.fragment(run_every=1)
def _job_view() -> None:
    """Mostra o avanço da pesquisa em curso e, quando termina, passa o resultado para o estado da sessão."""
    job = st.session_state.get("job")
    if job is None:
        return
    if job.finished:
        st.session_state.pop("job", None)
        if job.error:
            st.session_state["job_error"] = job.error
        else:
            st.session_state["search"] = job.payload
        st.rerun()
        return
    validating = job.stage == "validating"
    with st.status(t("Lojas concluídas; a validar os resultados...") if validating else t("A pesquisar nas lojas..."),
                   expanded=True):
        st.progress(1.0 if validating else job.done / max(job.total, 1),
                    text=t("{done}/{total} lojas", done=job.done, total=job.total) if job.total else t("A preparar o pedido..."))
        if job.items:
            st.markdown(ui.live_preview_html(job.items), unsafe_allow_html=True)
        if job.recent:
            def _mark(n: int, err: str | None) -> str:
                return t("{n} artigos", n=n) if n else (t("sem resultados") if err == NO_RESULTS else t("falhou"))
            st.caption(" · ".join(f"{store}: {_mark(n, err)}" for store, n, err in job.recent))


# =====================================================================
# Separador: Pesquisa
# =====================================================================
with tab_search:
    with st.container(key="hero"):
        st.markdown(ui.hero_html(_n_stores, _n_countries), unsafe_allow_html=True)
        with st.form("search_form", border=False):
            text = st.text_area(t("O que procuras?"), key="query", height=90, label_visibility="collapsed",
                                placeholder=t("Descreve o que queres: nome, especificações, orçamento, estado... sem limite de texto"))
            submitted = st.form_submit_button(t("Pesquisar"), type="primary", width="stretch")
        with st.container(key="chips"):
            for _col, _ex in zip(st.columns(len(EXAMPLES)), EXAMPLES):
                _col.button(_ex, key=f"ex-{_ex}", on_click=_pick_example, args=(_ex,))
        with SessionLocal() as _db:
            _recent = list(dict.fromkeys(q for q in recent_searches(_db, 5, owner=OWNER) if q not in EXAMPLES))   # sem repetidas: a chave do botão sai do texto
        if _recent:
            st.markdown(f'<div class="uas-recents-label">{ui.esc(t("Pesquisas recentes"))}</div>', unsafe_allow_html=True)
            with st.container(key="recents"):
                for _col, _q in zip(st.columns(len(_recent)), _recent):
                    _col.button(_q, key=f"rc-{hashlib.md5(_q.encode()).hexdigest()[:8]}", on_click=_pick_example, args=(_q,))
    go = submitted or st.session_state.pop("_go", False)

    _job_err = st.session_state.pop("job_error", None)
    if _job_err == "busy":
        st.warning(t("O servidor está ocupado com outras pesquisas. Tenta de novo daqui a instantes."))
    elif _job_err:
        st.error(t("A pesquisa falhou por um erro inesperado. Tenta de novo daqui a instantes."))

    if go and text.strip():
        if len(text) > settings.max_query_chars:
            st.error(t("O pedido é demasiado longo (máximo {n} caracteres).", n=settings.max_query_chars))
        elif "job" in st.session_state:
            st.info(t("Já há uma pesquisa em curso. Espera que termine."))
        elif not (_decision := check_search(OWNER)).ok:
            st.warning(t_dyn(_decision.reason) + " " + t("Tenta de novo daqui a {s} segundos.", s=_decision.retry_after_s))
        else:
            _start_search_job(text)
    if "job" in st.session_state:
        _job_view()

    # ---------- Resultados (re-ordenados sem voltar a pesquisar) ----------
    _running = "job" in st.session_state
    data = None if _running else st.session_state.get("search")
    if not data and not _running:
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
            st.warning(t("Ollama indisponível: o pedido foi interpretado só por regras (orçamento, estado, marca e "
                         "requisitos numéricos); preferências mais subtis podem ter-se perdido."))
        if LAST_RUN.get("skipped_titles"):
            st.warning(t("{n} títulos ficaram sem classificação por LLM (limite de tempo): "
                         "podem aparecer artigos de outra categoria. Volta a pesquisar daqui a 5 minutos para completar.", n=LAST_RUN["skipped_titles"]))
        if LAST_RUN["failed_titles"]:
            st.warning(t("{n} títulos classificados só pelas regras (Ollama desligado?).", n=LAST_RUN["failed_titles"]))

        # Stock/portes reais já verificados nas páginas de produtos (botão abaixo): reaplicados a cada rerun
        for _i in ranked:
            _f = st.session_state.get("facts", {}).get(_i.product.url)
            if _f:
                apply_facts(_i, _f, STORES.get(_i.product.store, {}), user.country)

        # ---------- Filtros dinâmicos (Agente 19): não voltam a pesquisar ----------
        opts = available_options(ranked)
        total_found = len(ranked)
        budget = money(req.max_budget) if req.max_budget else t("sem limite")
        with st.expander(t("Filtros e interpretação do pedido"), expanded=False):
            st.caption(t("{descricao} Termo pesquisado: **{termo}**. Orçamento máximo: **{orcamento}**. "
                         "Categoria: **{categoria}**. Tipo de pesquisa: {tipo}.", descricao=t_dyn(describe(req)), termo=term, orcamento=budget,
                         categoria=wanted or t("qualquer"), tipo=data.get("vertical") or t("todas as lojas")))
            f1, f2, f3 = st.columns(3)
            lo, hi = float(opts["min_total"]), float(opts["max_total"])
            lo_d, hi_d = lo * _RATE, hi * _RATE                       # o seletor mostra a moeda de apresentação; o filtro usa EUR
            price_range = (f1.slider(t("Custo total ({moeda})", moeda=_CUR_SYM), lo_d, hi_d, (lo_d, hi_d)) if hi_d > lo_d else (lo_d, hi_d))
            price_eur = (lo if price_range[0] <= lo_d + 1e-6 else price_range[0] / _RATE,
                         hi if price_range[1] >= hi_d - 1e-6 else price_range[1] / _RATE)
            f_stores = f2.multiselect(t("Lojas"), opts["stores"], placeholder=t("Todas"))
            f_conditions = f3.multiselect(t("Estado"), opts["conditions"], placeholder=t("Todos"))
            g1, g2, g3 = st.columns(3)
            f_countries = g1.multiselect(t("País de origem"), opts["countries"], placeholder=t("Todos"))
            f_text = g2.text_input(t("Palavras no título"))
            f_score = g3.slider(t("Score mínimo"), 0, 100, 0)
            h1, h2 = st.columns(2)
            only_own = h1.checkbox(t("Só vendidos pela própria loja"))
            only_ship = h2.checkbox(t("Só com portes conhecidos"))
            k1, k2, k3 = st.columns(3)
            f_regions = k1.multiselect(t("Região da loja"), opts["regions"], default=[r for r in user.regions if r in opts["regions"]],
                                       placeholder=t("Todas"))
            f_days = k2.number_input(t("Entrega máx. (dias, 0 = sem limite)"), 0, 120, user.max_delivery_days or 0)
            f_warr = k3.number_input(t("Garantia mín. (meses, 0 = sem)"), 0, 120, user.min_warranty_months or 0)
            no_risk = st.checkbox(t("Esconder vendedores de risco alto"), value=True)
            hide_oos = st.checkbox(t("Esconder artigos esgotados"), value=False,
                                   help=t("Por defeito aparecem no fim da lista: há lojas que avisam quando voltam a ter stock."))
        ranked = apply_filters(ranked, FilterSpec(
            min_total=price_eur[0] if hi > lo else None, max_total=price_eur[1] if hi > lo else None,
            stores=f_stores, conditions=f_conditions, countries=f_countries,
            only_own_seller=only_own, only_known_shipping=only_ship, min_score=float(f_score), text=f_text,
            regions=f_regions, max_delivery_days=f_days or None, min_warranty_months=f_warr or None,
            exclude_high_risk_vendors=no_risk, hide_out_of_stock=hide_oos,
        ))
        ranked = sort_items(ranked, sort_key)
        hidden = total_found - len(ranked)

        if not ranked:
            st.warning(t("Sem resultados dentro dos teus critérios. Alarga os filtros ou vê os rejeitados mais abaixo."))
        else:
            rows = to_rows(ranked)
            st.markdown(ui.summary_html(len(ranked), len({i.product.store for i in ranked}), min(i.total_cost for i in ranked)),
                        unsafe_allow_html=True)
            if hidden:
                st.caption(t("{n} artigo(s) escondido(s) pelos filtros.", n=hidden))

            # ---------- Barra de ferramentas ----------
            _t1, _t2, _t3, _t4 = st.columns(4)
            _t1.selectbox(t("Ordenar por"), list(SORT_OPTIONS), format_func=lambda k: t(SORT_OPTIONS[k]), key="sort_key")
            view = _t2.segmented_control(t("Vista"), ["cards", "table"], default="cards", key="view",
                                         format_func=lambda v: t("Cartões") if v == "cards" else t("Tabela")) or "cards"
            _t3.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
            _t3.download_button(t("Exportar para Excel (CSV)"), data=rows_to_csv(rows).encode("utf-8-sig"),
                                file_name=f"{slugify(term) or 'pesquisa'}.csv", mime="text/csv", width="stretch")
            _t4.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
            if _t4.button(t("Confirmar stock e portes (10 primeiros)"), width="stretch") and _allowed("facts"):
                with st.spinner(t("A abrir as páginas dos produtos...")):
                    _found, _errs = gather_facts(ranked, STORES, top=10)
                st.session_state.setdefault("facts", {}).update(_found)
                st.session_state["facts_errors"] = _errs
                st.rerun()
            if st.session_state.get("facts"):
                st.caption(t("{n} páginas de produto verificadas ({m} sem resposta).", n=len(st.session_state["facts"]),
                             m=len(st.session_state.get("facts_errors", {}))))

            if view == "table":
                _df, _fmts = ui.table_frame(rows, _RATE, _CUR_SYM)
                event = st.dataframe(
                    _df, hide_index=True, on_select="rerun", selection_mode="multi-row", key="results_table",
                    column_config={
                        t("Imagem"): st.column_config.ImageColumn(t("Foto")),
                        t("Link"): st.column_config.LinkColumn(t("Ver"), display_text=t("Abrir")),
                        **{c: st.column_config.NumberColumn(format=f) for c, f in _fmts.items()},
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
                            st.checkbox(t("Comparar ou guardar"), key=f"cmp-{_card_key(item)}")
                if shown < len(ranked):
                    st.button(t("Mostrar mais ({n} restantes)", n=len(ranked) - shown), width="stretch",
                              on_click=lambda: st.session_state.__setitem__("shown", shown + PAGE_SIZE))

            avisos = sorted({t_dyn(w) for i in ranked for w in i.warnings})
            if avisos:
                with st.expander(t("Avisos sobre os resultados ({n})", n=len(avisos))):
                    for w in avisos:
                        st.caption(f"⚠️ {w}")

        for loja, erro in data["errors"].items():
            if erro == NO_RESULTS:
                st.caption(t("Sem resultados em {loja}.", loja=loja))
            else:
                link = direct_search_url(loja, term)
                where = " · " + t("[pesquisar diretamente no site]({link})", link=link) if link else ""
                st.warning(t("Não deu para ler {loja}: {erro}{onde}", loja=loja, erro=t_dyn(erro), onde=where))

        if len(ranked) < MIN_RESULTS and rejected:
            close = near_misses(rejected, wanted, req.max_budget, min_budget=req.min_budget)
            if close:
                st.info(t("Poucos resultados. Quase cumprem o pedido (só falham estado, marca ou orçamento mínimo):"))
                st.dataframe(
                    pd.DataFrame([{t("Preço ({moeda})", moeda=_CUR_SYM): round(r.product.price * _RATE, 2), t("Loja"): r.product.store,
                                   t("Título"): r.product.title, t("Falha"): t_dyn(r.reason), t("Link"): r.product.url} for r in close]),
                    hide_index=True, column_config={t("Link"): st.column_config.LinkColumn(t("Link"), display_text=t("abrir"))},
                )

        if rejected:
            with st.expander(t("Rejeitados ({n})", n=len(rejected))):
                st.dataframe(ui.rejected_frame(rejected_rows(rejected), _RATE, _CUR_SYM), hide_index=True)

# =====================================================================
# Separador: Maiores lojas do mundo (ligação direta à pesquisa de cada uma)
# =====================================================================
with tab_top:
    _sites = load_top_sites()
    st.markdown("### " + t("As maiores lojas do mundo"))
    st.write(t("{n} lojas. Escreve o que procuras e abre a pesquisa diretamente em cada uma. As que já são lidas pela app "
               "mostram os resultados no separador Pesquisar; as outras (como a Amazon ou o Walmart, que bloqueiam leitura automática) "
               "abrem no site da própria loja.", n=len(_sites)))
    _last = (st.session_state.get("search") or {}).get("term", "")
    _term = st.text_input(t("O que procuras?"), value=_last, key="top_term", placeholder=t("Ex.: auscultadores bluetooth"))
    _c1, _c2 = st.columns(2)
    _regions = _c1.multiselect(t("Região"), list(TOP_REGIONS), format_func=lambda r: t_dyn(TOP_REGIONS[r]), key="top_regions", placeholder=t("Todas"))
    _cats = _c2.multiselect(t("Categoria"), [c for c in TOP_CATEGORIES if c != "ge"], format_func=lambda c: t_dyn(TOP_CATEGORIES[c]),
                            key="top_cats", placeholder=t("Todas"))
    _shown = filter_sites(_sites, _regions, _cats)
    _items = [{"rank": s.rank, "name": s.name, "country": s.country, "category": s.category,
               "href": search_link(s, _term), "status": in_app_status(s, STORES)} for s in _shown]
    for _it in _items:
        _it["category"] = t_dyn(TOP_CATEGORIES.get(_it["category"], _it["category"]))
    st.caption(t("{n} lojas", n=len(_items)) + (" · " + t("a pesquisa abre já com o teu termo") if _term.strip()
                                                  else " · " + t("escreve um termo para abrir a pesquisa já preenchida")))
    st.markdown(ui.sites_grid_html(_items), unsafe_allow_html=True)
    st.caption(t("A seleção é aproximada (volume e tráfego) e os endereços de pesquisa vêm de memória: se uma pesquisa não abrir, "
                 "a loja mudou o endereço; entra no site e pesquisa lá."))

# =====================================================================
# Separador: Favoritos (cartões, histórico de preço e alertas)
# =====================================================================
with tab_fav:
    with SessionLocal() as db:
        _folders = [f.name for f in list_folders(db, OWNER)]
        _alerts = check_alerts(db, owner=OWNER)
    _folder = st.segmented_control(t("Pasta"), ["*"] + _folders, default="*", key="fav_filter", label_visibility="collapsed",
                                   format_func=lambda f: t("Todas") if f == "*" else f) or "*"
    with SessionLocal() as db:
        _favs = list_favorites(db, None if _folder == "*" else _folder, owner=OWNER)
        _hist = favorite_histories(db, [f.id for f in _favs], owner=OWNER)

    _kind, _msg = st.session_state.pop("fav_msg", (None, None))
    if _msg:
        (st.success if _kind == "success" else st.error)(t_dyn(_msg))

    if st.button(t("Atualizar preços agora"), key="refresh_favs") and _allowed("refresh"):
        with st.spinner(t("A abrir a página de cada favorito...")):
            with SessionLocal() as _db:
                _r = refresh_favorites(_db, owner=OWNER)
        st.success(t("{a} verificados · {b} preços novos · {c} sem leitura", a=_r["checked"], b=_r["recorded"], c=len(_r["errors"])))
        for _u, _why in list(_r["errors"].items())[:5]:
            st.caption(f"⚠️ {_u}: {_why}")
        if _r["recorded"]:
            st.rerun()

    if _alerts:
        st.markdown("#### " + t("Alertas"))
        for a in _alerts:
            line = f"**{ui.md_escape(a.title[:70].strip())}** ({ui.md_escape(a.store)}): {t_dyn(a.message)}"
            if a.kind == "suspicious_promo":
                st.warning("⚠️ " + line)
            elif a.kind == "target_reached":
                st.success("🎯 " + line)
            else:
                st.success("📉 " + line)

    if not _favs:
        st.info(t("Ainda não tens favoritos nesta pasta. Nos resultados, marca «Comparar ou guardar» num artigo e escolhe "
                  "«Guardar nos favoritos»: passas a ver o histórico do preço e recebes um aviso quando chegar ao teu alvo."))
    else:
        st.markdown(ui.fav_summary_html(len(_favs), sum(f.last_price or 0 for f in _favs), sum(1 for f in _favs if f.below_target)),
                    unsafe_allow_html=True)
        for start in range(0, len(_favs), 4):
            for col, f in zip(st.columns(4), _favs[start:start + 4]):
                with col, st.container(key=f"card-fav-{f.id}"):
                    st.markdown(ui.fav_card_html(f.model_dump(), _hist.get(f.id)), unsafe_allow_html=True)
                    with st.popover(t("Gerir"), width="stretch"):
                        st.number_input(t("Preço-alvo (€, 0 = sem alvo)"), min_value=0.0, value=float(f.target_price or 0.0), step=5.0,
                                        key=f"t-{f.id}")
                        st.button(t("Guardar alvo"), key=f"ts-{f.id}", on_click=_set_target, args=(f.id,), width="stretch")
                        st.button(t("Remover dos favoritos"), key=f"rm-{f.id}", on_click=_remove_fav, args=(f.id,), width="stretch")
        st.caption(t("O preço atualiza-se quando voltas a pesquisar o artigo ou ao carregar em «Atualizar preços agora». "
                     "É o preço do artigo, sem portes."))

# =====================================================================
# Separador: Montar PC (pesquisa cada peça, confirma a compatibilidade e escolhe a combinação mais barata)
# =====================================================================
with tab_build:
    st.markdown("### " + t("Montar um PC completo"))
    st.write(t("Escreve as peças que queres (podes deixar campos vazios). Pesquisamos cada uma, confirmamos que encaixam "
               "umas nas outras e escolhemos a combinação compatível mais barata."))
    with st.form("build_form", border=False):
        _bcols = st.columns(2)
        _wanted = {slot: _bcols[n % 2].text_input(t(SLOT_LABELS[slot]) + (" " + t("(opcional)") if slot in OPTIONAL_SLOTS else ""),
                                                  key=f"build-{slot}", placeholder=t("Ex.: {x}", x=SLOT_EXAMPLES[slot]))
                   for n, slot in enumerate(SLOTS)}
        _budget = st.number_input(t("Orçamento total ({moeda}, 0 = sem limite)", moeda=_CUR_SYM), min_value=0.0, value=0.0, step=50.0)
        _go_build = st.form_submit_button(t("Montar PC"), type="primary", width="stretch")

    _berr = st.session_state.pop("build_error", None)
    if _berr == "busy":
        st.warning(t("O servidor está ocupado com outras pesquisas. Tenta de novo daqui a instantes."))
    elif _berr:
        st.error(t("A montagem falhou por um erro inesperado. Tenta de novo daqui a instantes."))

    if _go_build:
        if not any(v.strip() for v in _wanted.values()):
            st.warning(t("Escreve pelo menos uma peça."))
        elif any(len(v) > 120 for v in _wanted.values()):
            st.error(t("O pedido é demasiado longo (máximo {n} caracteres).", n=120))
        elif "build_job" in st.session_state:
            st.info(t("Já há uma montagem em curso. Espera que termine."))
        elif not (_bd := check_search(OWNER)).ok:
            st.warning(t_dyn(_bd.reason) + " " + t("Tenta de novo daqui a {s} segundos.", s=_bd.retry_after_s))
        elif _allowed("build"):
            _job = BuildJob({k: v.strip() for k, v in _wanted.items()}, (_budget / _RATE) if _budget > 0 else None)
            st.session_state["build_job"] = _job
            threading.Thread(
                target=contextvars.copy_context().run, args=(_run_build_job, _job),
                kwargs=dict(excluded=list(excluded), use_cache=use_cache, regions=user.regions or None, country=user.country),
                daemon=True, name="montar-pc").start()
    if "build_job" in st.session_state:
        _build_view()

    _res = st.session_state.get("build_result") if "build_job" not in st.session_state else None
    if _res:
        _build = _res["build"]
        if _res["missing"]:
            st.warning(t("Não encontrei opções para: {pecas}.", pecas=", ".join(t(SLOT_LABELS[s]) for s in _res["missing"])))
        if not _build:
            st.info(t("Não há peças suficientes para montar. Tenta termos mais simples."))
        else:
            if _build.compatible:
                st.success(t("Combinação compatível, a mais barata entre as opções encontradas."))
            else:
                st.error(t("Não encontrei uma combinação totalmente compatível. Problemas:") + "\n\n" + "\n".join(f"- {ui.md_escape(i)}" for i in _build.issues))
            for _w in _build.warnings:
                st.caption("⚠ " + ui.md_escape(_w))
            _over = _build.within_budget is False
            st.markdown(ui.summary_html(len(_build.selection), len({c.store for c in _build.selection.values()}), None)
                        + f'<div class="uas-summary"><span>{ui.esc(t("Total"))} <b>{ui.esc(ui.fmt_eur(_build.total))}</b></span>'
                        + (f'<span>{ui.esc(t("acima do orçamento de {v}", v=ui.fmt_eur(_res["budget"])))}</span>' if _over else "") + "</div>",
                        unsafe_allow_html=True)
            _rows = [{t("Peça"): t(SLOT_LABELS[s]), t("Loja"): ui.store_label(c.store),
                      t("Artigo"): c.title + (" " + t("(esgotado)") if not c.in_stock else "") + (" " + t("(usado)") if c.condition == "used" else ""),
                      t("Total"): ui.fmt_eur(c.total), t("Link"): ui.safe_href(c.url)}
                     for s, c in _build.selection.items()]
            st.dataframe(pd.DataFrame(_rows), hide_index=True,
                         column_config={t("Link"): st.column_config.LinkColumn(t("Ver"), display_text=t("Abrir"))})
            with st.expander(t("Alternativas por peça")):
                for s in SLOTS:
                    _opts = _res["options"].get(s)
                    if _opts:
                        st.markdown(f"**{ui.md_escape(t(SLOT_LABELS[s]))}**")
                        for c in _opts[:4]:
                            st.caption(f"{ui.fmt_eur(c.total)} · {ui.store_label(c.store)} · {ui.md_escape(c.title)}"
                                       + (" · " + t("esgotado") if not c.in_stock else ""))

# ---------- Estado das lojas (barra lateral), com o resultado da última pesquisa ----------
_last = st.session_state.get("search") or {}
_counts: dict[str, int] = {}
for _r in _last.get("results", []):
    _counts[_r.store] = _counts.get(_r.store, 0) + 1
with store_box:
    with st.expander(t("Lojas disponíveis ({n})", n=len(STORES))):
        st.dataframe(ui.store_frame(store_overview(STORES, excluded, _counts, _last.get("errors"), NO_RESULTS)), hide_index=True)

st.markdown(ui.footer_html(settings.site_base_url, settings.operator_name, settings.contact_email), unsafe_allow_html=True)
