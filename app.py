import random
import datetime as dt
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
import streamlit as st
from google.oauth2.service_account import Credentials

TZ = ZoneInfo("America/Bogota")
st.set_page_config(page_title="Notas y asistencia", page_icon="📚")

COLS = {
    "Config": ["clave", "valor"],
    "Estudiantes": ["codigo", "nombre", "grupo", "pin"],
    "Notas": ["codigo", "corte", "categoria", "actividad", "nota"],
    "Sesiones": ["sesion_id", "grupo", "fecha", "codigo_clase", "expira"],
    "Asistencia": ["sesion_id", "codigo", "hora"],
}


def ahora():
    return dt.datetime.now(TZ)


@st.cache_resource
def libro():
    cred = Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return gspread.authorize(cred).open_by_key(st.secrets["sheet_id"])


@st.cache_data(ttl=20)
def leer(hoja):
    datos = libro().worksheet(hoja).get_all_records(numericise_ignore=["all"])
    return pd.DataFrame(datos, columns=COLS[hoja]).astype(str)


def agregar(hoja, fila):
    libro().worksheet(hoja).append_row(fila, value_input_option="RAW")
    leer.clear()


def config():
    c = leer("Config")
    return dict(zip(c.clave, c.valor))


@st.cache_data(ttl=20)
def leer_notas_ancho():
    return libro().worksheet("Notas").get_all_values()


def notas():
    """La hoja Notas es tipo planilla: filas 1-3 = corte / categoria / actividad
    (desde la columna D), y desde la fila 4 un estudiante por fila (codigo en A).
    Aqui se convierte a formato largo: codigo, corte, categoria, actividad, nota.
    Una actividad solo se muestra a un grupo cuando al menos un estudiante de ese
    grupo ya tiene nota en ella (asi no aparecen 'pendientes' de actividades futuras)."""
    v = leer_notas_ancho()

    def g(fila, j):
        return fila[j].strip() if j < len(fila) else ""

    filas = []
    if len(v) >= 4:
        for fila in v[3:]:
            cod = g(fila, 0)
            if not cod:
                continue
            for j in range(3, len(v[2])):
                act = g(v[2], j)
                if act:
                    filas.append((cod, g(v[0], j), g(v[1], j).lower(), act, g(fila, j), j))
    n = pd.DataFrame(filas, columns=["codigo", "corte", "categoria", "actividad", "nota", "col"])
    n["nota"] = pd.to_numeric(n.nota.str.replace(",", "."), errors="coerce")
    est = leer("Estudiantes")[["codigo", "grupo"]].drop_duplicates("codigo")
    n = n.merge(est, on="codigo", how="inner")
    visibles = n.dropna(subset=["nota"])[["grupo", "col"]].drop_duplicates()
    n = n.merge(visibles, on=["grupo", "col"], how="inner")
    return n.drop(columns=["grupo", "col"]).reset_index(drop=True)


def nota_corte(g):
    """Cada quiz va solo; talleres y retos se promedian en una nota cada uno;
    todo eso se promedia. Lo no calificado (vacío) se ignora."""
    items = g[g.categoria == "quiz"].nota.dropna().tolist()
    for cat in ("taller", "reto"):
        s = g[g.categoria == cat].nota.dropna()
        if len(s):
            items.append(s.mean())
    return sum(items) / len(items) if items else None


def fallas(cod, grupo):
    ses = leer("Sesiones")
    ses = ses[ses.grupo == grupo]
    cerradas = ses[ses.expira.map(dt.datetime.fromisoformat) < ahora()]
    pres = leer("Asistencia")
    p = pres[(pres.codigo == cod) & pres.sesion_id.isin(cerradas.sesion_id)]
    return len(cerradas) - p.sesion_id.nunique(), len(cerradas)


def txt_nota(x):
    return "pendiente" if pd.isna(x) else f"{x:.1f}"


# ---------------------------------------------------------------- estudiante
def vista_estudiante(cfg):
    st.title("📚 Mis notas y asistencia")
    if "est" not in st.session_state:
        with st.form("login"):
            c = st.text_input("Código estudiantil").strip()
            p = st.text_input("PIN", type="password").strip()
            if st.form_submit_button("Entrar"):
                e = leer("Estudiantes")
                r = e[(e.codigo == c) & (e.pin == p)]
                if r.empty:
                    st.error("Código o PIN incorrectos")
                else:
                    st.session_state.est = r.iloc[0].to_dict()
                    st.rerun()
        return

    e = st.session_state.est
    st.subheader(f"{e['nombre']} · grupo {e['grupo']}")
    if st.button("Salir"):
        del st.session_state["est"]
        st.rerun()

    # --- asistencia
    st.markdown("### Asistencia")
    with st.form("asist"):
        cod = st.text_input("Código de la clase de hoy").strip()
        if st.form_submit_button("Registrar asistencia"):
            ses = leer("Sesiones")
            ses = ses[(ses.grupo == e["grupo"]) & (ses.codigo_clase == cod)]
            ses = ses[ses.expira.map(dt.datetime.fromisoformat) > ahora()]
            if ses.empty:
                st.error("Código inválido o vencido")
            else:
                sid = ses.iloc[-1].sesion_id
                pres = leer("Asistencia")
                if ((pres.sesion_id == sid) & (pres.codigo == e["codigo"])).any():
                    st.info("Ya estabas registrado en esta clase")
                else:
                    agregar("Asistencia", [sid, e["codigo"], ahora().isoformat()])
                    st.success("Asistencia registrada ✅")
    maxf = int(cfg.get("max_fallas", 7))
    f, total = fallas(e["codigo"], e["grupo"])
    c1, c2 = st.columns(2)
    c1.metric("Fallas", f"{f} de {maxf}")
    c2.metric("Clases dadas", total)
    st.progress(min(f / maxf, 1.0))
    if f >= maxf:
        st.error("Llegaste al límite de fallas.")
    elif f == maxf - 1:
        st.warning("Una falla más y llegas al límite.")

    # --- notas
    st.markdown("### Notas")
    n = notas()
    n = n[n.codigo == e["codigo"]]
    if n.empty:
        st.info("Aún no hay notas registradas.")
    for corte in sorted(n.corte.unique()):
        g = n[n.corte == corte]
        nc = nota_corte(g)
        with st.expander(f"Corte {corte} · nota: {txt_nota(nc)}", expanded=True):
            v = g[["categoria", "actividad", "nota"]].copy()
            v["nota"] = v.nota.map(txt_nota)
            st.dataframe(v, hide_index=True, use_container_width=True)


# ------------------------------------------------------------------- docente
def vista_docente(cfg):
    st.title("👨‍🏫 Panel docente")
    est = leer("Estudiantes")
    g = st.selectbox("Grupo", sorted(est.grupo.unique()))
    ins = est[est.grupo == g]
    t1, t2, t3 = st.tabs(["Asistencia", "Resumen", "Pendientes"])

    with t1:
        if st.button("➕ Nueva sesión de clase"):
            cod = f"{random.randint(0, 99999):05d}"
            exp = ahora() + dt.timedelta(minutes=int(cfg.get("minutos_codigo", 10)))
            sid = f"{g}-{ahora():%Y%m%d%H%M}"
            agregar("Sesiones", [sid, g, f"{ahora():%Y-%m-%d}", cod, exp.isoformat()])
        ses = leer("Sesiones")
        ses = ses[ses.grupo == g]
        if ses.empty:
            st.info("Aún no hay sesiones para este grupo.")
        else:
            u = ses.iloc[-1]
            st.markdown(f"## Código: `{u.codigo_clase}`")
            st.caption(f"Vence a las {u.expira[11:16]}")
            pres = leer("Asistencia")
            pres = pres[pres.sesion_id == u.sesion_id]
            st.metric("Presentes", f"{len(pres)} de {len(ins)} inscritos")
            if st.button("🔄 Actualizar"):
                leer.clear()
                st.rerun()
            faltan = ins[~ins.codigo.isin(pres.codigo)]
            with st.expander("Sin registrar"):
                st.dataframe(faltan[["codigo", "nombre"]], hide_index=True)
                if not faltan.empty:
                    man = st.selectbox("Registrar presente a mano", faltan.codigo)
                    if st.button("Registrar"):
                        agregar("Asistencia", [u.sesion_id, man, ahora().isoformat()])
                        st.rerun()

    with t2:
        n = notas()
        filas = []
        for _, r in ins.iterrows():
            f, _t = fallas(r.codigo, g)
            fila = {"codigo": r.codigo, "nombre": r.nombre, "fallas": f}
            ng = n[n.codigo == r.codigo]
            for c in sorted(n.corte.unique()):
                fila[f"corte {c}"] = txt_nota(nota_corte(ng[ng.corte == c]) if len(ng) else None)
            filas.append(fila)
        st.dataframe(pd.DataFrame(filas), hide_index=True, use_container_width=True)

    with t3:
        n = notas()
        n = n[n.codigo.isin(ins.codigo) & n.nota.isna()]
        if n.empty:
            st.success("No hay actividades pendientes por calificar 🎉")
        else:
            p = n.groupby(["corte", "categoria", "actividad"]).size().reset_index(name="sin calificar")
            st.dataframe(p, hide_index=True, use_container_width=True)


# ---------------------------------------------------------------------- main
cfg = config()
st.sidebar.title(cfg.get("semestre", "Semestre"))
modo = st.sidebar.radio("Soy", ["Estudiante", "Docente"])
if modo == "Estudiante":
    vista_estudiante(cfg)
else:
    if st.session_state.get("docente"):
        vista_docente(cfg)
    else:
        with st.form("clave"):
            k = st.text_input("Clave docente", type="password")
            if st.form_submit_button("Entrar") and k == st.secrets["clave_docente"]:
                st.session_state.docente = True
                st.rerun()
