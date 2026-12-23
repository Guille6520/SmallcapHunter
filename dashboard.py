"""
dashboard.py — interfaz Streamlit de SmallCap Hunter

Seis vistas (y una séptima, personal y apagada por defecto, ver más abajo):
  - Panorama: el embudo completo (de miles de empresas a un puñado de
    candidatas) y los últimos veredictos de los agentes.
  - Candidatas: todas las candidatas vigentes, ordenadas por el mejor voto de
    los Detectives, con el sello del Auditor de cada análisis y qué cambió
    desde la última pasada.
  - Sectores: el ETF del sector de cada candidata frente al Russell 2000 y
    titulares del tema. Es información de contexto: los agentes no la ven.
  - Empresa: la ficha de una candidata — scores desagregados, compras
    de insiders, evolución de revenue y margen, el MD&A real, lo que
    dijeron los Detectives y el sello (VERIFICADO / CON_AVISOS) con que el
    Auditor valoró cada análisis. El Auditor no da un veredicto propio.
  - Chat: conversación libre con un LLM que tiene delante el MISMO
    contexto que vio el Detective (scores, insiders, MD&A, veredictos).
    Para preguntarle cosas como "¿por qué el score temporal es tan
    bajo?" o "resúmeme los riesgos en dos frases".
  - Observabilidad: coste, latencia y tasa de error de cada llamada real
    a un LLM (Detective, Auditor, chat, resumen de negocio) — ver
    vista_observabilidad() y la tabla llm_calls en schema.sql.
  - Seguimiento (solo si MOSTRAR_SEGUIMIENTO=1 en el .env): vista personal
    de quien analiza; sin esa variable no aparece ni se descargan precios.

El chat reutiliza obtener_contexto_empresa de detective.py — así lo que
el chat "sabe" de una empresa es exactamente lo que sabe el pipeline,
no una versión distinta. Nota honesta: el chat NO pasa por el
verificador de citas (es conversación, no análisis persistido), así que
sus respuestas pueden contener imprecisiones — el veredicto de una
empresa es el de sus Detectives (tabla auditorias, ver votos.py), no lo
que diga el chat.

Cómo lanzarlo:
  streamlit run dashboard.py
"""

import os
import json
import time
import logging

import altair as alt
import pandas as pd
import psycopg2
import streamlit as st

from detective import (
    obtener_contexto_empresa, MAX_CARACTERES_MDA, RespuestaLLM, registrar_llamada_llm,
    describir_error, clasificar_error,
)
from notificador_telegram import enviar_telegram
from votos import ORDEN_VEREDICTO, con_sello, mejor_voto, texto_sello, texto_votos
from verificaciones import VERSION_AUDITOR, asegurar_esquema as asegurar_esquema_verificaciones
from dotenv import load_dotenv

# Cargo el .env de la carpeta si existe — así las claves no dependen de
# pegarlas a mano en cada sesión nueva de PowerShell.
load_dotenv()

log = logging.getLogger(__name__)

DB_CONFIG = {
    "host":     os.getenv("DB_HOST", "127.0.0.1"),
    "port":     os.getenv("DB_PORT", "5434"),
    "dbname":   os.getenv("DB_NAME", "smallcap_hunter"),
    "user":     os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

st.set_page_config(
    page_title="SmallCap Hunter",
    page_icon="🦄",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Un poco de CSS para que no parezca el Streamlit por defecto de todos
# los tutoriales: tarjetas con borde suave, cabecera con degradado, y
# los veredictos con su color de semáforo.
st.markdown("""
<style>
    .cabecera {
        background: linear-gradient(90deg, #1a1a2e 0%, #16213e 60%, #0f3460 100%);
        padding: 1.2rem 1.6rem;
        border-radius: 14px;
        margin-bottom: 1rem;
    }
    .cabecera h1 { color: #e94560; margin: 0; font-size: 1.9rem; }
    .cabecera p  { color: #cfd8e3; margin: 0.3rem 0 0 0; font-size: 0.95rem; }
    [data-testid="stMetric"] {
        background: rgba(151, 166, 195, 0.08);
        border: 1px solid rgba(151, 166, 195, 0.25);
        border-radius: 12px;
        padding: 0.8rem;
    }
    .veredicto-MUY_INTERESANTE  { color: #21bf73; font-weight: 700; }
    .veredicto-INTERESANTE      { color: #f0a500; font-weight: 700; }
    .veredicto-NADA_INTERESANTE { color: #e94560; font-weight: 700; }
    .veredicto-ALUCINACION      { color: #9b59b6; font-weight: 700; }
</style>
""", unsafe_allow_html=True)


# ---------- acceso a datos ----------

@st.cache_resource
def conectar_db():
    conn = psycopg2.connect(**DB_CONFIG)
    # autocommit: sobre todo lecturas, con una excepción -- el cacheo de
    # resumen_negocio en obtener_resumen_negocio() sí escribe. Es una
    # sola sentencia de bajo riesgo, no necesita transacción explícita.
    conn.autocommit = True
    return conn


@st.cache_data(ttl=120)
def query_df(sql: str, params: tuple = None) -> pd.DataFrame:
    """Query -> DataFrame, cacheada 2 minutos para no machacar la BD
    con cada rerun de Streamlit (que re-ejecuta el script entero)."""
    conn = conectar_db()
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        columnas = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=columnas)
    finally:
        cur.close()


def leer_corte(conn=None) -> int:
    df = query_df("select valor from configuracion where clave = 'score_minimo_llm'")
    return int(df.iloc[0]["valor"]) if not df.empty else 25


# ---------- llamadas LLM para el chat (texto libre, sin JSON) ----------

def chat_claude(mensajes: list) -> str:
    # Ocupa el hueco que antes tenía "groq" (Nemotron vía OpenRouter,
    # retirado en sep-2026: JSON roto y 429/503 frecuentes, medido a mano
    # en esas pasadas). La API de Anthropic lleva el system prompt
    # aparte, no como un mensaje más de la lista -- lo separo aquí.
    from anthropic import Anthropic
    sistema = next((m["content"] for m in mensajes if m["role"] == "system"), None)
    turnos = [m for m in mensajes if m["role"] != "system"]
    cliente = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    # La API rechaza system=None con un 400 ("Input should be a valid array"):
    # el resumen de negocio no lleva mensaje de sistema, y con Claude fallaba
    # siempre por eso. Solo lo paso si existe.
    extra = {"system": sistema} if sistema else {}
    respuesta = cliente.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1500,
        messages=turnos,
        **extra,
    )
    return RespuestaLLM(
        respuesta.content[0].text,
        tokens_entrada=respuesta.usage.input_tokens,
        tokens_salida=respuesta.usage.output_tokens,
    )


def chat_gemini(mensajes: list) -> str:
    # Gemini no usa el formato de roles de OpenAI — aplano la
    # conversación en un solo texto. Para un chat de consulta sobre
    # una empresa es más que suficiente.
    from google import genai
    cliente = genai.Client(api_key=os.environ["GEMINI_API_KEY"].strip())
    plano = "\n\n".join(
        f"[{m['role'].upper()}]\n{m['content']}" for m in mensajes
    )
    respuesta = cliente.models.generate_content(
        model="gemini-2.5-flash",
        contents=plano + "\n\n[ASSISTANT]\n",
    )
    uso = getattr(respuesta, "usage_metadata", None)
    return RespuestaLLM(
        respuesta.text,
        tokens_entrada=getattr(uso, "prompt_token_count", None) if uso else None,
        tokens_salida=getattr(uso, "candidates_token_count", None) if uso else None,
    )


def construir_contexto_chat(conn, ticker: str) -> str:
    """
    El system prompt del chat: el mismo contexto que ve el Detective,
    más los veredictos ya emitidos. Con instrucción explícita de
    ceñirse a estos datos — el chat no tiene verificador de citas
    detrás, así que al menos le acoto la materia prima.
    """
    contexto = obtener_contexto_empresa(conn, ticker)
    if not contexto:
        return None

    sp, sc, st_, scat, stotal = contexto["scores"] or (0, 0, 0, 0, 0)

    insiders = "\n".join(
        f"- {n} ({c or 'cargo no especificado'}): ${imp:,.0f} el {f}"
        for n, c, f, imp in contexto["transacciones"] if imp is not None
    ) or "(sin detalle de importes)"

    veredictos = query_df(
        """
        select a.modelo_llm, a.veredicto, a.fecha_analisis, a.respuesta_llm
        from auditorias a join empresas e on e.id = a.empresa_id
        where e.ticker = %s and a.veredicto is not null and a.respuesta_llm ? 'veredicto_preliminar'
        order by a.fecha_analisis desc limit 6
        """,
        (ticker,)
    )
    resumen_veredictos = "\n".join(
        f"- {r.modelo_llm} ({r.fecha_analisis:%Y-%m-%d}): {r.veredicto}"
        for r in veredictos.itertuples()
    ) or "(todavía sin análisis LLM)"

    mda = (contexto["texto_mda"] or "(sin MD&A descargado)")[:MAX_CARACTERES_MDA]

    return f"""Eres el analista de SmallCap Hunter, un sistema que busca small caps en fase pre-explosiva. El usuario va a conversar contigo sobre UNA empresa concreta. Responde en español, breve y directo, y básate SOLO en los datos de abajo. Si algo no está en estos datos, di que no lo tienes — no lo inventes.

EMPRESA: {contexto['nombre']} ({ticker}) | Sector: {contexto['sector']} | Bolsa: {contexto['bolsa']} | Market cap: ${(contexto['market_cap'] or 0):,.0f}

SCORES CAPA 2 (0-10 cada uno): precio 52w={sp}, convicción insiders={sc}, aceleración={st_}, catalizador={scat}, TOTAL={stotal}/40

COMPRAS DE INSIDERS RECIENTES:
{insiders}

VEREDICTOS DE LOS AGENTES:
{resumen_veredictos}

MD&A DEL ÚLTIMO 10-Q (puede estar recortado):
\"\"\"{mda}\"\"\""""


def obtener_resumen_negocio(conn, empresa_id: int, contexto: dict) -> str:
    """Resumen corto de a qué se dedica la empresa, en lenguaje llano.
    No es parte del análisis de inversión (no pasa por el Detective ni
    el verificador de citas) -- se genera una vez y se cachea en
    empresas.resumen_negocio.

    Pruebo Claude primero y caigo a Gemini si falla -- la cuota de
    Gemini (20/día) la comparte el pipeline real (Detective/Auditor), y
    no quiero que esta función, que es un extra cosmético, se la coma
    antes de que la necesite un análisis de verdad. El resultado se
    cachea para siempre en empresas.resumen_negocio (una sola llamada
    por empresa en toda su vida), así que el céntimo de Claude aquí es
    irrelevante frente a proteger la cuota diaria compartida.
    """
    cur = conn.cursor()
    cur.execute("select resumen_negocio from empresas where id = %s", (empresa_id,))
    existente = cur.fetchone()[0]
    if existente:
        cur.close()
        return existente

    prompt = f"""Explica en 2-3 frases, en español y sin jerga financiera, a qué se dedica esta empresa: qué vende, a quién, y en qué sector opera. Básate solo en esto:

EMPRESA: {contexto['nombre']} ({contexto['ticker']})
Sector: {contexto['sector']}

TEXTO MD&A:
\"\"\"{(contexto['texto_mda'] or '')[:4000]}\"\"\"

No hables de resultados financieros ni de si es buena inversión, solo de qué hace la empresa."""

    mensajes = [{"role": "user", "content": prompt}]
    resumen, errores = None, []
    for nombre, llamar in [("claude", chat_claude), ("gemini", chat_gemini)]:
        t0 = time.time()
        try:
            resumen = llamar(mensajes)
            registrar_llamada_llm(
                origen="resumen_negocio", modelo=nombre, ticker=contexto.get("ticker"),
                tokens_entrada=getattr(resumen, "tokens_entrada", None),
                tokens_salida=getattr(resumen, "tokens_salida", None),
                segundos=time.time() - t0, exito=True,
            )
            break
        except Exception as e:
            registrar_llamada_llm(
                origen="resumen_negocio", modelo=nombre, ticker=contexto.get("ticker"),
                segundos=time.time() - t0, exito=False, tipo_error=describir_error(e),
            )
            errores.append(f"{nombre}: {str(e)[:150]}")

    if resumen is None:
        cur.close()
        return "(no se pudo generar -- " + " | ".join(errores) + ")"

    cur.execute("update empresas set resumen_negocio = %s where id = %s", (resumen, empresa_id))
    cur.close()
    return resumen


# ---------- componentes de la interfaz ----------

def cabecera():
    st.markdown(
        '<div class="cabecera"><h1>🦄 SmallCap Hunter</h1>'
        '<p>Small caps con señales tempranas de mejora — '
        'insiders + aceleración + agentes LLM con citas verificadas</p></div>',
        unsafe_allow_html=True,
    )


def vista_panorama():
    corte = leer_corte()

    totales = query_df("""
        select
            count(*)                                            as total,
            count(*) FILTER (where activa)                      as activas,
            count(*) FILTER (where estado = 'filtros_ok')       as filtros_ok,
            count(*) FILTER (where estado = 'scoring_ok')       as scoring_ok
        from empresas
    """).iloc[0]

    # Las cuento desde los análisis y no desde empresas.estado: ese valor
    # ('analizada') está en el esquema pero ningún paso del pipeline lo
    # escribe nunca, así que la métrica salía siempre en 0.
    analizadas = query_df("""
        select count(distinct a.empresa_id) as n
        from auditorias a join empresas e on e.id = a.empresa_id
        where e.activa
          and a.veredicto is not null
          and a.respuesta_llm ? 'veredicto_preliminar'
    """).iloc[0]["n"]

    candidatas_llm = query_df(
        """
        select count(distinct empresa_id) as n
        from auditorias where veredicto is null and score_total >= %s
        """, (corte,)
    ).iloc[0]["n"]

    seguras = query_df(
        "select count(distinct empresa_id) as n from (select distinct on (empresa_id, modelo_llm) empresa_id, veredicto from auditorias where veredicto is not null and respuesta_llm ? 'veredicto_preliminar' and modelo_llm in ('claude', 'gemini') order by empresa_id, modelo_llm, fecha_analisis desc) u "
        "where veredicto = 'MUY_INTERESANTE'"
    ).iloc[0]["n"]

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Empresas descubiertas", f"{totales.total:,}")
    c2.metric("Activas", f"{totales.activas:,}")
    c3.metric("Pasaron Capa 1", f"{totales.filtros_ok + totales.scoring_ok:,}")
    c4.metric(f"Candidatas LLM (≥{corte}/40)", f"{candidatas_llm:,}")
    c5.metric("Analizadas por agentes", f"{analizadas:,}")
    c6.metric("Muy interesantes", f"{seguras:,}")

    st.divider()

    izq, der = st.columns([3, 2])

    with izq:
        st.subheader("Ranking Capa 2")
        ranking = query_df(
            """
            select e.ticker, e.nombre, e.sector, e.market_cap_usd,
                   a.score_precio as precio, a.score_conviccion as conviccion,
                   a.score_temporal as temporal, a.score_catalizador as catalizador,
                   a.score_total as total
            from auditorias a
            join empresas e on e.id = a.empresa_id
            where a.veredicto is null
            order by a.score_total desc
            limit 50
            """
        )
        if ranking.empty:
            st.info("Todavía no hay scoring. Ejecuta filtro_capa1.py y scorer_capa2.py.")
        else:
            ranking["market_cap_usd"] = ranking["market_cap_usd"].map(
                lambda v: f"${v/1e6:,.0f}M" if pd.notna(v) else "—"
            )
            st.dataframe(
                ranking,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "total": st.column_config.ProgressColumn(
                        "total /40", min_value=0, max_value=40, format="%d"
                    ),
                },
            )

    with der:
        st.subheader("Últimos veredictos de los agentes")
        veredictos = query_df(
            """
            select e.ticker, a.modelo_llm as modelo, a.veredicto,
                   a.fecha_analisis::DATE as fecha
            from auditorias a
            join empresas e on e.id = a.empresa_id
            where a.veredicto is not null
              and a.respuesta_llm ? 'veredicto_preliminar'
            order by a.fecha_analisis desc
            limit 20
            """
        )
        if veredictos.empty:
            st.info("Aún no hay análisis LLM. Ejecuta detective.py sobre alguna candidata.")
        else:
            for r in veredictos.itertuples():
                st.markdown(
                    f"**{r.ticker}** · {r.modelo} · {r.fecha} → "
                    f"<span class='veredicto-{r.veredicto}'>{r.veredicto}</span>",
                    unsafe_allow_html=True,
                )


# Un análisis de más de esto se marca como posiblemente desfasado: los
# puntos fuertes/débiles describen la empresa el día que se analizó, no hoy.
DIAS_ANALISIS_ANTIGUO = 90

ETIQUETA_VEREDICTO = {
    "MUY_INTERESANTE": "🟢 MUY_INTERESANTE",
    "INTERESANTE": "🟠 INTERESANTE",
    "NADA_INTERESANTE": "🔴 NADA_INTERESANTE",
    "ALUCINACION": "🟣 ALUCINACION",
}
# El orden (ORDEN_VEREDICTO) vive en votos.py, con sus tests.


def _dias_desde(fecha):
    """Días transcurridos desde una fecha o timestamp; None si no hay fecha."""
    if fecha is None or pd.isna(fecha):
        return None
    return (pd.Timestamp.now().normalize() - pd.Timestamp(fecha).normalize()).days


def _hace(fecha) -> str:
    dias = _dias_desde(fecha)
    if dias is None:
        return "—"
    return f"hace {dias} d" if dias < 365 else f"hace {dias / 365:.1f} años"


def _texto_analisis(fecha) -> str:
    dias = _dias_desde(fecha)
    if dias is None:
        return "—"
    aviso = "⚠️ " if dias > DIAS_ANALISIS_ANTIGUO else ""
    return f"{aviso}{fecha:%Y-%m-%d} ({_hace(fecha)})"


def _leer_candidatas(corte_llm: int) -> pd.DataFrame:
    """Todas las empresas con veredicto, más las que tienen score >=
    corte_llm aunque ningún agente las haya analizado todavía.

    El veredicto de una empresa es el de sus Detectives (voto_claude y voto_gemini,
    el último de cada uno), nunca el del Auditor: ver votos.py. «veredicto» es el
    mejor de los dos votos y sirve para ordenar. sello_claude / sello_gemini son el sello
    del Auditor sobre ese último análisis (VERIFICADO / CON_AVISOS, o nulo si aún no se
    ha verificado): no cambian el voto, dicen cuánto fiarse de él."""
    asegurar_esquema_verificaciones(conectar_db())
    df = query_df(
        """
        with ids as (
            select empresa_id from auditorias where veredicto is not null
            union
            select empresa_id from auditorias
            where veredicto is null and score_total >= %s
        )
        select e.id, e.ticker, e.nombre, e.sector,
               vc.veredicto as voto_claude, vg.veredicto as voto_gemini,
               sc.sello as sello_claude, sg.sello as sello_gemini,
               greatest(vc.fecha_analisis, vg.fecha_analisis) as fecha_analisis,
               capa2.score_total,
               ins.ultima_compra
        from ids
        join empresas e on e.id = ids.empresa_id
        left join lateral (
            select id, veredicto, fecha_analisis from auditorias
            where empresa_id = e.id and modelo_llm = 'claude' and veredicto is not null
              and respuesta_llm ? 'veredicto_preliminar'
            order by fecha_analisis desc limit 1
        ) vc on true
        left join lateral (
            select id, veredicto, fecha_analisis from auditorias
            where empresa_id = e.id and modelo_llm = 'gemini' and veredicto is not null
              and respuesta_llm ? 'veredicto_preliminar'
            order by fecha_analisis desc limit 1
        ) vg on true
        left join lateral (
            select sello from verificaciones
            where detective_auditoria_id = vc.id and version_auditor = %s
            order by fecha desc limit 1
        ) sc on true
        left join lateral (
            select sello from verificaciones
            where detective_auditoria_id = vg.id and version_auditor = %s
            order by fecha desc limit 1
        ) sg on true
        left join lateral (
            select score_total from auditorias
            where empresa_id = e.id and veredicto is null
            order by fecha_analisis desc limit 1
        ) capa2 on true
        left join lateral (
            select max(fecha_transaccion) as ultima_compra
            from insider_transactions
            where empresa_id = e.id and tipo_transaccion = 'P'
        ) ins on true
        """,
        (corte_llm, VERSION_AUDITOR, VERSION_AUDITOR),
    )
    df["veredicto"] = [mejor_voto(c, g) for c, g in zip(df["voto_claude"], df["voto_gemini"])]
    return df


def _tabla_candidatas(df: pd.DataFrame, con_score: bool) -> pd.DataFrame:
    tabla = pd.DataFrame({
        "Ticker": df["ticker"],
        "Empresa": df["nombre"],
        "Claude": [con_sello(e, s) for e, s in zip(df["voto_claude"].map(ETIQUETA_VEREDICTO).fillna("⚪ sin voto"),
                                                    df["sello_claude"])],
        "Gemini": [con_sello(e, s) for e, s in zip(df["voto_gemini"].map(ETIQUETA_VEREDICTO).fillna("⚪ sin voto"),
                                                    df["sello_gemini"])],
        "Último análisis": df["fecha_analisis"].map(_texto_analisis),
        "Última compra de insiders": df["ultima_compra"].map(
            lambda f: "—" if pd.isna(f) else f"{f:%Y-%m-%d} ({_hace(f)})"
        ),
    })
    if con_score:
        tabla.insert(4, "Score /40", df["score_total"])
    return tabla


def _detalle_candidata(conn, r, con_score: bool):
    empresa_id = int(r["id"])
    ticker = r["ticker"]
    veredicto = r["veredicto"] if isinstance(r["veredicto"], str) else None

    with st.container(border=True):
        st.markdown(f"#### {ticker} — {r['nombre']}")
        score = f"score {int(r['score_total'])}/40" if con_score else "sin score vigente"
        etiqueta = (
            f"<span class='veredicto-{veredicto}'>{texto_votos(r['voto_claude'], r['voto_gemini'])}</span>"
            if veredicto else "sin analizar"
        )
        st.markdown(
            f"{r['sector'] or '—'} · {score} · {etiqueta} · última compra de "
            f"insiders: {_hace(r['ultima_compra'])}",
            unsafe_allow_html=True,
        )

        # La generación va detrás de un botón a propósito: Streamlit
        # ejecuta el código de la página en CADA rerun, y llamar aquí
        # directo a un LLM disparaba una petición por empresa sin resumen,
        # todas seguidas, y saturaba la cuota (429 en cascada, visto en
        # real). La comprobación de caché sí es solo una lectura de BD.
        st.markdown("**A qué se dedica**")
        cur = conn.cursor()
        cur.execute("select resumen_negocio from empresas where id = %s", (empresa_id,))
        resumen_cacheado = cur.fetchone()[0]
        cur.close()

        if resumen_cacheado:
            st.markdown(sin_latex(resumen_cacheado))
        elif st.button("Generar resumen del negocio", key=f"resumen_{empresa_id}"):
            contexto = obtener_contexto_empresa(conn, ticker)
            with st.spinner("Generando..."):
                st.markdown(sin_latex(obtener_resumen_negocio(conn, empresa_id, contexto)))
        else:
            st.caption("Pulsa el botón para generarlo (una sola vez, queda guardado).")

        # Un análisis por modelo (los dos Detectives son votos ciegos y
        # pueden discrepar, y cada uno tiene su fecha), el más reciente
        # de cada uno.
        analisis = query_df(
            """select modelo_llm, fecha_analisis, respuesta_llm
               from auditorias
               where empresa_id = %s and respuesta_llm ? 'puntos_fuertes'
               order by fecha_analisis desc""",
            (empresa_id,)
        )
        if analisis.empty:
            st.info("Todavía sin análisis de los agentes.")
            return

        for a in analisis.drop_duplicates("modelo_llm").itertuples():
            resp = a.respuesta_llm if isinstance(a.respuesta_llm, dict) else json.loads(a.respuesta_llm or "{}")
            st.markdown(
                f"**Detective {a.modelo_llm}** · análisis del "
                f"{a.fecha_analisis:%Y-%m-%d} ({_hace(a.fecha_analisis)})"
            )
            dias = _dias_desde(a.fecha_analisis)
            if dias is not None and dias > DIAS_ANALISIS_ANTIGUO:
                st.warning(
                    f"Este análisis tiene {dias} días: puede no reflejar la "
                    "situación actual de la empresa."
                )
            for titulo, clave_json in (
                ("Puntos fuertes", "puntos_fuertes"),
                ("Puntos débiles", "puntos_debiles"),
            ):
                puntos = resp.get(clave_json) or []
                if puntos:
                    st.markdown(sin_latex(f"**{titulo}**\n" + "\n".join(f"- {p}" for p in puntos)))


def _bloque_candidatas(conn, df: pd.DataFrame, clave: str, con_score: bool):
    """Tabla con selección de una fila y, debajo, el detalle de esa empresa."""
    df = df.reset_index(drop=True)
    evento = st.dataframe(
        _tabla_candidatas(df, con_score),
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="single-row",
        # len(df) en la clave: si cambia la lista (p. ej. al marcar el
        # checkbox) la selección anterior ya no apunta a la misma fila.
        key=f"tabla_{clave}_{len(df)}",
        column_config=(
            {"Score /40": st.column_config.ProgressColumn(
                "Score /40", min_value=0, max_value=40, format="%d"
            )} if con_score else None
        ),
    )
    filas = evento.selection.rows
    if filas and filas[0] < len(df):
        _detalle_candidata(conn, df.iloc[filas[0]], con_score)
    else:
        st.caption("Selecciona una fila para ver el resumen, los puntos fuertes y los débiles.")


def _bloque_cambios():
    """Qué cambió desde la última pasada (ver cambios.py): quién entra y sale de la
    lista, a quién le cambia el score y qué análisis cambiaron de veredicto."""
    import cambios

    try:
        # Sin conn.close(): la conexión es la compartida de st.cache_resource, y cerrarla
        # dejaba sin base de datos al resto de vistas hasta reiniciar el dashboard.
        conn = conectar_db()
        lista = cambios.leer_cambios_de_lista(conn)
        veredictos = cambios.leer_cambios_de_veredicto(conn)
    except Exception as e:
        st.warning(f"No pude calcular los cambios: {e}")
        return

    with st.expander("🔄 Qué cambió desde la última pasada"):
        if not lista["hay_historial"]:
            st.info(
                "Todavía solo hay una foto de las candidatas. Las entradas, salidas y cambios de score se "
                "verán a partir de la próxima pasada del orquestador."
            )
        else:
            st.caption(f"Entre el {lista['desde']:%d/%m/%Y} y el {lista['hasta']:%d/%m/%Y}.")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Entran", len(lista["entran"]))
            c2.metric("Salen", len(lista["salen"]))
            c3.metric("Suben de score", len(lista["suben"]))
            c4.metric("Bajan de score", len(lista["bajan"]))
            for titulo, clave, formato in (
                ("Entran en la lista", "entran", lambda f: f"**{f[0]}** · {f[1]} · score {f[2]}"),
                ("Salen de la lista", "salen", lambda f: f"**{f[0]}** · {f[1]} · tenía {f[2]}"),
                ("Suben de score", "suben", lambda f: f"**{f[0]}** · {f[1]} · {f[2]} → {f[3]}"),
                ("Bajan de score", "bajan", lambda f: f"**{f[0]}** · {f[1]} · {f[2]} → {f[3]}"),
            ):
                if lista[clave]:
                    st.markdown(f"**{titulo}**")
                    for fila in lista[clave]:
                        st.markdown("- " + sin_latex(formato(fila)))

        st.markdown(f"**Análisis que cambiaron de veredicto** (últimos {cambios.DIAS_VEREDICTOS} días)")
        if not veredictos:
            st.caption("Ninguno: cada modelo dio el mismo veredicto que la vez anterior.")
        else:
            st.dataframe(
                pd.DataFrame(veredictos, columns=["ticker", "empresa", "modelo", "antes", "ahora", "fecha"]),
                hide_index=True, use_container_width=True,
            )
            st.caption(
                "Ojo: si el cambio coincide con un cambio de prompt o de protocolo, refleja la nueva forma de "
                "preguntar y no un cambio en la empresa."
            )


def vista_candidatas():
    st.subheader("🏆 Candidatas por interés")
    corte = leer_corte()
    incluir_bajo_corte = st.checkbox(
        f"Incluir también las que no llegan al corte de LLM (score < {corte}/40)"
    )
    st.caption(
        "Ordenadas por el mejor voto de los dos Detectives y luego por score. "
        "El veredicto es el de los Detectives. El Auditor no opina: verifica cada análisis "
        "contra el texto original y le pone un sello (✅ las cifras y afirmaciones se "
        "sostienen · ⚠️ hay avisos, míralos en la ficha · sin sello: aún sin verificar). "
        "Las que aún no han pasado por los agentes salen como «sin voto». "
        "Selecciona una fila para ver el detalle."
    )

    # score_total y veredicto viven en filas DISTINTAS: scorer_capa2.py
    # crea la fila con el score real (veredicto is null), y el
    # Detective/Auditor insertan una fila aparte con el veredicto pero
    # score_total a 0 por defecto -- mismo patrón que ya separa
    # vista_panorama() en dos queries.
    #
    # Una empresa con veredicto pero sin fila de score es una que Capa 1
    # descartó después (su cluster de insiders ya no entra en el horizonte
    # de recencia): pierde su score a propósito, para que el orquestador
    # no siga gastando LLM en ella. Va a un bloque aparte, abajo -- si se
    # mezclara, su veredicto viejo la pondría la primera.
    candidatas = _leer_candidatas(0 if incluir_bajo_corte else corte)
    if candidatas.empty:
        st.info("Todavía no hay candidatas ni veredictos.")
        return

    _bloque_cambios()

    candidatas["orden"] = candidatas["veredicto"].fillna("SIN_ANALIZAR").map(ORDEN_VEREDICTO)
    vigentes = candidatas[candidatas["score_total"].notna()].sort_values(
        ["orden", "score_total"], ascending=[True, False]
    )
    antiguas = candidatas[candidatas["score_total"].isna()].sort_values(["orden", "ticker"])

    conn = conectar_db()
    if vigentes.empty:
        st.info("Ninguna empresa pasa ahora mismo la Capa 1 con score suficiente.")
    else:
        _bloque_candidatas(conn, vigentes, "vigentes", con_score=True)

    if not antiguas.empty:
        st.divider()
        st.subheader("Señal de insiders antigua (fuera de Capa 1)")
        st.caption(
            "Ya tienen veredicto, pero su cluster de insiders no entra en el "
            "horizonte de recencia de Capa 1 (12 meses por defecto), así que "
            "el pipeline ya no las trata como candidatas. Solo para consulta."
        )
        _bloque_candidatas(conn, antiguas, "antiguas", con_score=False)


def vista_empresa(ticker: str):
    conn = conectar_db()
    contexto = obtener_contexto_empresa(conn, ticker)
    if not contexto:
        st.error(f"{ticker} no está en la base de datos")
        return

    sp, sc, st_, scat, stotal = contexto["scores"] or (0, 0, 0, 0, 0)

    st.subheader(f"{contexto['nombre']} ({ticker})")
    st.caption(
        f"{contexto['sector'] or 'sector desconocido'} · {contexto['bolsa'] or '—'} · "
        f"market cap ${(contexto['market_cap'] or 0):,.0f}"
    )

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Precio 52w", f"{sp}/10")
    m2.metric("Convicción", f"{sc}/10")
    m3.metric("Aceleración", f"{st_}/10")
    m4.metric("Catalizador", f"{scat}/10")
    m5.metric("TOTAL", f"{stotal}/40")

    izq, der = st.columns(2)

    with izq:
        st.markdown("##### Revenue trimestral")
        serie = query_df(
            """
            select mt.fecha_fin, revenue, gross_profit
            from metricas_trimestrales mt
            join empresas e on e.id = mt.empresa_id
            where e.ticker = %s and revenue is not null
            order by mt.fecha_fin
            """,
            (ticker,)
        )
        if serie.empty:
            st.info("Sin métricas trimestrales para esta empresa.")
        else:
            mostrar_grafico(grafico_por_cierre(serie, "revenue"))
            con_margen = serie.dropna(subset=["gross_profit"]).copy()
            if not con_margen.empty:
                con_margen["margen bruto %"] = (
                    100 * con_margen["gross_profit"] / con_margen["revenue"]
                ).round(1)
                st.markdown("##### Margen bruto (%)")
                mostrar_grafico(grafico_por_cierre(con_margen, "margen bruto %", linea=True))

    with der:
        st.markdown("##### Compras de insiders (últimas 10)")
        compras = pd.DataFrame(
            contexto["transacciones"],
            columns=["insider", "cargo", "fecha", "importe"],
        )
        if compras.empty:
            st.info("Sin compras P registradas.")
        else:
            compras["importe"] = compras["importe"].map(
                lambda v: f"${v:,.0f}" if pd.notna(v) else "—"
            )
            st.dataframe(compras, use_container_width=True, hide_index=True)

    if contexto["texto_mda"]:
        anio, trim = contexto["mda_anio_trim"]
        with st.expander(f"MD&A del 10-Q ({anio} Q{trim}) — el texto que leen los agentes"):
            st.text(contexto["texto_mda"][:15000])

    st.divider()
    st.markdown("##### Análisis de los agentes")
    analisis = query_df(
        """
        select a.id, a.modelo_llm, a.veredicto, a.fecha_analisis,
               a.respuesta_llm, a.verificacion_citas
        from auditorias a join empresas e on e.id = a.empresa_id
        where e.ticker = %s and a.veredicto is not null
        order by a.fecha_analisis desc
        """,
        (ticker,)
    )
    # El sello del Auditor de cada análisis (el más reciente si hay varios)
    asegurar_esquema_verificaciones(conectar_db())
    sellos = query_df(
        """
        select v.detective_auditoria_id, v.modelo_auditor, v.sello, v.resumen
        from verificaciones v join empresas e on e.id = v.empresa_id
        where e.ticker = %s and v.version_auditor = %s
        order by v.fecha desc
        """,
        (ticker, VERSION_AUDITOR)
    )
    sello_de = {}
    for s in sellos.itertuples():
        sello_de.setdefault(int(s.detective_auditoria_id), s)
    if analisis.empty:
        st.info(
            f"Sin análisis LLM todavía. Lánzalo con: "
            f"`python detective.py --ticker {ticker} --modelo claude`"
        )
    for r in analisis.itertuples():
        # psycopg2 devuelve JSONB como dict; si viniera como texto, lo parseo
        resp = r.respuesta_llm if isinstance(r.respuesta_llm, dict) else json.loads(r.respuesta_llm or "{}")
        verif = r.verificacion_citas if isinstance(r.verificacion_citas, dict) else json.loads(r.verificacion_citas or "{}")
        es_auditor = "veredicto_auditor" in resp

        with st.container(border=True):
            st.markdown(
                f"**{'Auditor v1 (retirado: daba un veredicto propio)' if es_auditor else 'Detective'}** · {r.modelo_llm} · "
                f"{r.fecha_analisis:%Y-%m-%d %H:%M} → "
                f"<span class='veredicto-{r.veredicto}'>{r.veredicto}</span> · "
                + texto_citas_verificadas(verif),
                unsafe_allow_html=True,
            )
            if es_auditor:
                st.markdown(sin_latex(resp.get("justificacion", "")))
                if resp.get("riesgos_omitidos_por_detective"):
                    st.markdown(sin_latex("Riesgos que el Detective no vio: " +
                             "; ".join(resp["riesgos_omitidos_por_detective"])))
                if resp.get("fortalezas_omitidas_por_detective"):
                    st.markdown(sin_latex("Fortalezas que el Detective no vio: " +
                             "; ".join(resp["fortalezas_omitidas_por_detective"])))
            else:
                if resp.get("catalizador_no_obvio"):
                    st.markdown(sin_latex(f"**Catalizador:** {resp['catalizador_no_obvio']}"))
                if resp.get("tesis_inversion"):
                    st.markdown(sin_latex(f"**Tesis:** {resp['tesis_inversion']}"))
                if resp.get("riesgos"):
                    st.markdown(sin_latex("**Riesgos:** " + "; ".join(resp["riesgos"])))
                mostrar_sello(sello_de.get(int(r.id)))

            mostrar_citas(resp, verif)


def sin_latex(texto: str) -> str:
    """Streamlit lee el $ como LaTeX: "$1.2M ... $3M" se pintaba como una
    fórmula en cursiva gris. Lo escapo en todo texto que viene de un modelo."""
    return str(texto).replace("$", r"\$")


MOTIVO_CIFRA = {
    "sin_soporte": "no aparece en el texto ni se deriva de él",
    "contradicha": "el texto da otra cifra",
    "derivacion_sin_base": "dice que es un cálculo, pero los números del cálculo no están en el texto",
    "sin_adjudicar": "el programa no la encontró en el texto y el Auditor no la comentó",
}


def mostrar_sello(s):
    """El sello del Auditor sobre un análisis de Detective y, si hay avisos, qué los
    causa. `s` es la fila de `verificaciones` (o None si aún no se ha verificado)."""
    if s is None:
        st.caption(texto_sello(None))
        return
    resumen = s.resumen if isinstance(s.resumen, dict) else json.loads(s.resumen or "{}")
    st.markdown(
        f"**{texto_sello(s.sello, resumen.get('n_avisos'), s.modelo_auditor)}** · "
        f"{resumen.get('respaldadas', 0)} de {resumen.get('n_afirmaciones', 0)} afirmaciones respaldadas "
        f"por el texto original"
        + (f" · {resumen['sin_respaldo']} sin respaldo" if resumen.get("sin_respaldo") else "")
    )
    avisos, contradichas, riesgos = (resumen.get("avisos_cifras") or [], resumen.get("afirmaciones_contradichas") or [],
                                     resumen.get("riesgos_omitidos") or [])
    if not (avisos or contradichas or riesgos):
        return
    with st.expander("Qué ha encontrado el Auditor"):
        for a in avisos:
            linea = f"- **Cifra «{a.get('cifra')}»**: {MOTIVO_CIFRA.get(a.get('motivo'), a.get('motivo'))}."
            if a.get("explicacion"):
                linea += f" {a['explicacion']}"
            if a.get("contexto"):
                linea += f" _(en la tesis: …{a['contexto']}…)_"
            st.markdown(sin_latex(linea))
        for c in contradichas:
            st.markdown(sin_latex(f"- **El texto contradice esta afirmación:** {c.get('afirmacion')}  \n"
                                  f"  Cita del documento: «{c.get('cita_literal')}»"))
        if riesgos:
            st.markdown("**Riesgos del texto que la tesis no menciona** (cada uno con su cita comprobada):")
            for r in riesgos:
                st.markdown(sin_latex(f"- {r.get('riesgo')}  \n  «{r.get('cita_literal')}»"))


# Un color fijo por modelo en todos los gráficos (el color sigue a la entidad,
# no a su posición). Son los dos primeros del orden categórico validado en
# daltonismo; groq es histórico y va en gris para que no compita.
COLORES_MODELO = {"claude": "#2a78d6", "gemini": "#eb6834", "groq": "#9a9892"}
COLOR_CON_SOPORTE = "#1baf7a"
COLOR_LITERAL = "#9a9892"
COLORES_SELLO = {"VERIFICADO": "#1baf7a", "CON_AVISOS": "#e8a33d"}


def _estilo(grafico: alt.Chart, alto: int = None) -> alt.Chart:
    """Estilo común: sin marco, cuadrícula casi invisible y ejes en un gris
    medio que se lee igual con el tema claro y el oscuro. Un gráfico
    facetado no admite height en la raíz: ese se lo pongo yo por dentro."""
    if alto:
        grafico = grafico.properties(height=alto)
    return (
        grafico
        .configure_view(stroke=None)
        .configure_axis(
            labelColor="#8a8984", titleColor="#8a8984", domainColor="#8a8984",
            tickColor="#8a8984", gridColor="#8a8984", gridOpacity=0.22, labelFontSize=12,
        )
        .configure_legend(labelColor="#8a8984", titleColor="#8a8984", labelFontSize=12, symbolType="square")
    )


def grafico_por_cierre(serie: pd.DataFrame, campo: str, linea: bool = False) -> alt.Chart:
    """Un valor por trimestre, colocado por su fecha de cierre. Uso la fecha
    completa y no el año y trimestre fiscal: la SEC repite a veces ese nombre
    en dos trimestres, y sus barras se sumarían. En el eje se lee «sep 2025»."""
    datos = pd.DataFrame({
        "cierre": pd.to_datetime(serie["fecha_fin"]).dt.strftime("%Y-%m-%d"),
        "valor": serie[campo].astype(float),
    })
    meses = "['ene','feb','mar','abr','may','jun','jul','ago','sep','oct','nov','dic']"
    base = alt.Chart(datos).encode(
        x=alt.X("cierre:O", title=None, axis=alt.Axis(
            labelExpr=f"{meses}[+split(datum.value, '-')[1] - 1] + ' ' + split(datum.value, '-')[0]",
            labelAngle=-90, labelOverlap=True)),
        y=alt.Y("valor:Q", title=None, axis=alt.Axis(format="~s")),
        tooltip=[alt.Tooltip("cierre:N", title="cierre"), alt.Tooltip("valor:Q", title=campo, format=",")],
    )
    if linea:
        return base.mark_line(strokeWidth=2, color="#2a78d6", point=True)
    return base.mark_bar(color="#2a78d6")


def mostrar_grafico(grafico: alt.Chart, alto: int = 240):
    """alto=None para un gráfico facetado (lleva su altura dentro)."""
    st.altair_chart(_estilo(grafico, alto), use_container_width=True, theme=None)


def texto_citas_verificadas(verif: dict) -> str:
    """Cabecera de cada análisis. Los del protocolo 2 guardan cuántas citas
    tienen soporte; los anteriores solo cuántas eran literales."""
    total = verif.get("citas_totales", "—")
    if "citas_soportadas" in verif:
        texto = f"citas con soporte {verif['citas_soportadas']}/{total}"
        if verif.get("citas_debiles"):
            texto += " · ⚠️ citas débiles"
        return texto
    return f"citas literales {verif.get('citas_verificadas', '—')}/{total}"


ETIQUETA_TIPO_CITA = {
    "exacta": "✅ exacta",
    "exacta_sin_puntuacion": "✅ exacta (otra puntuación)",
    "fragmentos": "✅ fragmentos unidos",
    "insiders": "✅ coincide con el Form 4",
    "editada": "☑️ casi literal",
    "tabla": "☑️ cifras de la misma tabla",
    "score_del_sistema": "❌ es un score nuestro, no del documento",
    "traducida": "❌ traducida: no se puede comprobar",
    "parafrasis": "❌ parafraseada",
    "sin_soporte": "❌ sin soporte en el texto",
    "demasiado_corta": "❌ demasiado corta",
}


def mostrar_citas(resp: dict, verif: dict):
    """Cada cita tal como está en el documento (inglés), su traducción para
    leerla y el resultado de la comprobación. La traducción la escribe el
    modelo y NO se verifica: lo comprobado es la cita original."""
    detalle = verif.get("detalle") or []
    if not detalle:
        return
    with st.expander(f"Citas ({len(detalle)})"):
        for d in detalle:
            etiqueta = ETIQUETA_TIPO_CITA.get(d.get("tipo"), "✅ verificada" if d.get("verificada") else "❌ no verificada")
            # El $ lo interpreta Streamlit como LaTeX ("$1.2M ... $3M" se
            # pintaría como una fórmula), así que lo escapo.
            st.markdown(sin_latex(f"**{d.get('afirmacion', '')}** — {etiqueta}"))
            st.markdown(sin_latex(f"> {d.get('cita_literal', '')}"))
            if d.get("cita_es"):
                st.caption(sin_latex(f"Traducción (del modelo, sin verificar): {d['cita_es']}"))


def vista_observabilidad():
    """
    Coste, latencia y tasa de error de cada llamada real a un LLM --
    Detective, Auditor, chat y resumen de negocio. Nace de una necesidad
    real: para decidir si cambiar de modelo en sep-2026 tuvimos que
    comprobar a mano, día tras día, el panel de cada proveedor
    (OpenRouter, Anthropic). Esto lo deja registrado en el propio
    sistema, con datos reales, no estimados a ojo.
    """
    st.subheader("📈 Costes y fiabilidad")
    st.caption(
        "Cada llamada real a un LLM se registra en llm_calls al hacerse "
        "-- coste, latencia y errores del propio sistema, no de un panel externo."
    )
    bloque_alertas()
    bloque_cuota_gemini()

    resumen = query_df("""
        select count(*) as llamadas,
               count(*) filter (where exito) as exitos,
               coalesce(sum(coste_estimado_usd), 0) as coste_total,
               avg(latencia_segundos) as latencia_media
        from llm_calls
        where fecha >= now() - interval '30 days'
    """)

    if resumen.empty or resumen.iloc[0]["llamadas"] == 0:
        st.info(
            "Todavía no hay llamadas registradas en los últimos 30 días. "
            "Se rellena solo según se usa el sistema (detective.py, "
            "auditor.py, el chat y el resumen de negocio del dashboard)."
        )
        bloque_calidad()
        return

    r = resumen.iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Llamadas (30d)", f"{int(r.llamadas):,}")
    c2.metric("Tasa de éxito", f"{100 * r.exitos / r.llamadas:.0f}%")
    c3.metric("Coste estimado (30d)", f"${r.coste_total:.2f}")
    c4.metric("Latencia media", f"{r.latencia_media:.1f}s")

    st.divider()
    izq, der = st.columns(2)

    with izq:
        st.markdown("**Por modelo**")
        por_modelo = query_df("""
            select modelo,
                   count(*) as llamadas,
                   round(100.0 * count(*) filter (where exito) / count(*), 0) as pct_exito,
                   coalesce(sum(coste_estimado_usd), 0) as coste,
                   percentile_cont(0.5) within group (order by latencia_segundos) as p50,
                   percentile_cont(0.95) within group (order by latencia_segundos) as p95
            from llm_calls
            where fecha >= now() - interval '30 days'
            group by modelo
            order by llamadas desc
        """)
        # numeric de Postgres llega como Decimal y Streamlit lo pinta mal
        # (escalado); a float para que las columnas y el gráfico se vean bien.
        por_modelo[["pct_exito", "coste"]] = por_modelo[["pct_exito", "coste"]].astype(float)
        st.dataframe(
            por_modelo, use_container_width=True, hide_index=True,
            column_config={
                "pct_exito": st.column_config.ProgressColumn(
                    "% éxito", min_value=0, max_value=100, format="%d%%"
                ),
                "coste": st.column_config.NumberColumn("coste $", format="$%.3f"),
                "p50": st.column_config.NumberColumn("p50 (s)", format="%.1f"),
                "p95": st.column_config.NumberColumn("p95 (s)", format="%.1f"),
            },
        )

    with der:
        st.markdown("**Gasto diario**")
        # Un día sin llamadas es un día de 0 $, no un día que no existe: con
        # la serie incompleta el gráfico unía dos puntos lejanos con una
        # diagonal y parecía un gasto que crece de forma constante.
        diario = query_df("""
            select d::date as dia, m.modelo,
                   coalesce(sum(l.coste_estimado_usd), 0) as coste
            from generate_series(current_date - 29, current_date, interval '1 day') d
            cross join (select modelo from llm_calls
                        where fecha >= now() - interval '30 days'
                        group by modelo
                        having coalesce(sum(coste_estimado_usd), 0) > 0) m
            left join llm_calls l
              on l.modelo = m.modelo and l.fecha::date = d::date
            group by 1, 2 order by 1, 2
        """)
        if not diario.empty:
            diario["coste"] = diario["coste"].astype(float)
            con_coste = list(diario["modelo"].unique())
            mostrar_grafico(
                alt.Chart(diario).mark_bar(size=8, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
                    x=alt.X("dia:T", timeUnit="yearmonthdate", title=None,
                            axis=alt.Axis(format="%d %b", labelAngle=0, tickCount=6)),
                    y=alt.Y("coste:Q", title="USD por día", axis=alt.Axis(format="$.2f")),
                    color=alt.Color(
                        "modelo:N", title=None,
                        scale=alt.Scale(domain=con_coste, range=[COLORES_MODELO.get(m, "#9a9892") for m in con_coste]),
                        legend=alt.Legend(orient="top"),
                    ),
                    tooltip=[alt.Tooltip("dia:T", title="día", format="%d %b"),
                             alt.Tooltip("modelo:N"),
                             alt.Tooltip("coste:Q", title="USD", format="$.3f")],
                )
            )
            st.caption("Solo los modelos con coste: Gemini va en el tier gratuito.")
        else:
            st.caption("Sin coste registrado todavía (p.ej. si solo se ha usado Gemini gratis).")

    st.divider()
    bloque_coste_por_empresa()
    bloque_errores()
    bloque_calidad()


@st.cache_data(ttl=120)
def _cuota_gemini() -> tuple:
    """(usadas hoy, momento de renovación en hora de Madrid), cacheado 2 min."""
    import cuota_gemini
    conn = conectar_db()
    return cuota_gemini.usadas_hoy(conn), cuota_gemini.renovacion(conn)


def bloque_cuota_gemini():
    """Cuánta cuota gratuita de Gemini llevamos gastada hoy (20 peticiones al
    día, se renueva a medianoche hora del Pacífico). Sale de llm_calls, así
    que solo cuenta lo que hizo este sistema."""
    import cuota_gemini
    try:
        usadas, renovacion = _cuota_gemini()
    except Exception as e:
        st.caption(f"No pude leer la cuota de Gemini: {e}")
        return
    limite = cuota_gemini.LIMITE_DIARIO_POR_DEFECTO
    st.progress(
        min(usadas / limite, 1.0),
        text=f"Cuota gratuita de Gemini hoy: {usadas} de {limite} llamadas "
             f"· se renueva el {renovacion:%d/%m a las %H:%M} (hora de Madrid)",
    )


@st.cache_data(ttl=120)
def _alertas_activas() -> list:
    """Cacheadas 2 minutos como el resto de consultas del dashboard. Usa la
    conexión compartida de conectar_db(): no se cierra aquí."""
    from alertas import leer_metricas, evaluar
    return evaluar(leer_metricas(conectar_db()))


def bloque_alertas():
    """Las mismas reglas que avisan por Telegram al final de cada pasada
    (alertas.py), pero a la vista: lo que está mal ahora mismo, o que no hay
    nada. Si la consulta falla, la pestaña sigue funcionando sin el banner."""
    try:
        alertas = _alertas_activas()
    except Exception as e:
        st.caption(f"No pude evaluar las alertas: {e}")
        return

    if not alertas:
        st.success("Sin alertas activas: errores, cuota de Gemini, gasto y calidad de citas dentro de lo normal.")
        return
    for a in sorted(alertas, key=lambda x: x.gravedad != "critica"):
        (st.error if a.gravedad == "critica" else st.warning)(sin_latex(a.mensaje), icon="🔴" if a.gravedad == "critica" else "🟡")


def bloque_coste_por_empresa():
    """Cuánto cuesta analizar una empresa, no solo cuánto se gasta en total:
    las llamadas del Detective y del Auditor de cada ticker, con sus tokens.
    Sirve para estimar el coste de ampliar el universo (cuántas candidatas se
    pueden analizar con un presupuesto) y para ver si alguna empresa se lleva
    mucho más de lo normal (p. ej. por reintentos tras un JSON cortado)."""
    por_empresa = query_df("""
        select ticker,
               count(*) as llamadas,
               count(*) filter (where not exito) as fallos,
               coalesce(sum(tokens_entrada), 0) as tokens_entrada,
               coalesce(sum(tokens_salida), 0) as tokens_salida,
               coalesce(sum(coste_estimado_usd), 0) as coste
        from llm_calls
        where ticker is not null and origen in ('detective', 'auditor')
          and fecha >= now() - interval '30 days'
        group by ticker
        order by coste desc
    """)
    if por_empresa.empty:
        return
    por_empresa["coste"] = por_empresa["coste"].astype(float)
    st.markdown("**Coste por empresa analizada (30 días)**")
    c1, c2, c3 = st.columns(3)
    c1.metric("Empresas con análisis", f"{len(por_empresa)}")
    c2.metric("Coste medio por empresa", f"${por_empresa['coste'].mean():.3f}")
    c3.metric("La más cara", f"${por_empresa['coste'].max():.3f}", por_empresa.iloc[0]["ticker"], delta_color="off")
    with st.expander("Las 15 que más han costado"):
        st.dataframe(
            por_empresa.head(15), use_container_width=True, hide_index=True,
            column_config={"coste": st.column_config.NumberColumn("coste $", format="$%.3f")},
        )
    st.caption(
        "Incluye los reintentos y las llamadas fallidas, que también se pagan. "
        "Gemini va en el tier gratuito y no suma coste."
    )


def bloque_errores():
    """
    Por qué fallan las llamadas, no solo cuántas. Cada error se guarda con
    una categoría (cuota, proveedor saturado, JSON cortado por el tope de
    tokens...) para que un "87% de éxito" diga también qué arreglar: una
    cuota agotada se arregla esperando o pagando, un JSON truncado
    subiendo max_tokens, un JSON roto cambiando el prompt o el modelo. Las
    filas anteriores a la clasificación se categorizan al leerlas.
    """
    errores = query_df("""
        select fecha, origen, modelo, ticker, tipo_error
        from llm_calls
        where not exito and fecha >= now() - interval '30 days'
        order by fecha desc
    """)
    st.markdown("**Errores por tipo (30 días)**")
    if errores.empty:
        st.success("Sin errores registrados en los últimos 30 días.")
        return

    errores["tipo"] = errores["tipo_error"].map(clasificar_error)
    errores["detalle"] = errores["tipo_error"].fillna("").str.replace(
        r"^[a-z_0-9]+:\s*", "", regex=True
    )
    por_tipo = errores.groupby(["tipo", "modelo"]).size().reset_index(name="n")
    orden = por_tipo.groupby("tipo")["n"].sum().sort_values(ascending=False).index.tolist()

    base = alt.Chart(por_tipo).encode(
        y=alt.Y("tipo:N", title=None, sort=orden),
        x=alt.X("n:Q", title="errores", axis=alt.Axis(tickMinStep=1)),
        color=alt.Color(
            "modelo:N", title=None,
            scale=alt.Scale(domain=list(COLORES_MODELO), range=list(COLORES_MODELO.values())),
            legend=alt.Legend(orient="top"),
        ),
    )
    mostrar_grafico(
        base.mark_bar(size=18, stroke="white", strokeWidth=1.5).encode(
            tooltip=[alt.Tooltip("tipo:N"), alt.Tooltip("modelo:N"), alt.Tooltip("n:Q", title="errores")],
        ),
        alto=max(90, 46 * len(orden)),
    )
    st.caption(
        "Los errores anteriores al 19-oct-2026 no distinguían el JSON cortado por el "
        "tope de tokens: salen como json_invalido aunque algunos fueran truncados."
    )

    st.markdown("**Últimos errores**")
    st.dataframe(
        errores[["fecha", "origen", "modelo", "ticker", "tipo", "detalle"]].head(20),
        use_container_width=True, hide_index=True,
    )


def bloque_calidad():
    """
    La calidad de lo que dicen los modelos, no solo lo que cuestan: qué
    parte de sus citas existe de verdad en el documento, cuántos análisis
    acaba marcando el verificador como ALUCINACION, qué sellos pone el
    Auditor a los análisis (y qué hacía el de la v1 con el veredicto del
    Detective, como histórico) y cuánto coinciden los dos modelos.
    Sale de lo que el pipeline ya guarda en auditorias y verificaciones:
    ninguna llamada extra a un LLM.

    Dos porcentajes, a propósito. "Literales" es el estricto de siempre: la
    cita aparece tal cual en el documento. "Con soporte" es el del
    verificador v2 (guiones, fragmentos unidos con "...", compras de
    insiders contra el Form 4, tablas), que es el que decide la etiqueta
    ALUCINACION. Se enseñan los dos y separados por protocolo para poder
    comprobar si el prompt nuevo (citas en inglés, sin traducir) hace que
    los modelos copien mejor, no solo que la vara sea más generosa. Los
    análisis anteriores al protocolo 2 no tienen el segundo número.
    """
    st.divider()
    st.subheader("🎯 Calidad del análisis por modelo")
    st.caption(
        "Calculado sobre los análisis ya guardados, sin llamadas extra a ningún "
        "LLM. \"Literales\" es el porcentaje estricto de siempre (la cita está "
        "copiada tal cual); \"con soporte\" es el del verificador nuevo y es el "
        "que decide la etiqueta ALUCINACION. El protocolo 1 es el anterior "
        "(citas traducidas al español); el 2, el actual (citas en inglés + "
        "traducción aparte). Los análisis \"groq\" son históricos y no son "
        "comparables uno a uno."
    )

    calidad = query_df("""
        select modelo_llm as modelo,
               coalesce((respuesta_llm->>'version_protocolo')::int, 1) as protocolo,
               count(*) as analisis,
               round(avg((verificacion_citas->>'porcentaje_verificado')::numeric), 0)::float as pct_literal,
               round(avg((verificacion_citas->>'porcentaje_soportado')::numeric), 0)::float as pct_soportado,
               count(*) filter (where veredicto = 'ALUCINACION') as alucinacion,
               count(*) filter (where veredicto = 'MUY_INTERESANTE') as muy_interesante,
               count(*) filter (where veredicto = 'INTERESANTE') as interesante,
               count(*) filter (where veredicto = 'NADA_INTERESANTE') as nada_interesante
        from auditorias
        where veredicto is not null
          and respuesta_llm ? 'veredicto_preliminar'
          and verificacion_citas is not null
        group by 1, 2
        order by 1, 2
    """)
    if calidad.empty:
        st.info("Todavía no hay análisis del Detective con citas verificadas.")
        return

    st.dataframe(
        calidad, use_container_width=True, hide_index=True,
        column_config={
            "pct_literal": st.column_config.ProgressColumn(
                "% citas literales", min_value=0, max_value=100, format="%d%%"
            ),
            "pct_soportado": st.column_config.ProgressColumn(
                "% citas con soporte", min_value=0, max_value=100, format="%d%%"
            ),
            "analisis": "análisis",
            "alucinacion": "marcados ALUCINACION",
            "muy_interesante": "muy interesante",
            "interesante": "interesante",
            "nada_interesante": "nada interesante",
        },
    )

    izq, der = st.columns(2)

    with izq:
        st.markdown("**Citas por modelo y protocolo**")
        # Claude y Gemini, protocolo 1 (anterior) frente al 2 (actual). Los
        # groq históricos no se dibujan: son de otra época y de otro prompt.
        # El protocolo 1 no tiene "% con soporte" (el verificador nuevo no
        # existía), así que ahí solo hay barra de literales.
        datos = calidad[calidad["modelo"].isin(["claude", "gemini"])].melt(
            id_vars=["modelo", "protocolo"], value_vars=["pct_literal", "pct_soportado"],
            var_name="metrica", value_name="pct",
        ).dropna(subset=["pct"])
        datos["metrica"] = datos["metrica"].map(
            {"pct_literal": "literales", "pct_soportado": "con soporte"}
        )
        datos["protocolo"] = "protocolo " + datos["protocolo"].astype(str)
        if not datos.empty:
            base = alt.Chart(datos).encode(
                x=alt.X("protocolo:N", title=None, axis=alt.Axis(labelAngle=0)),
                xOffset=alt.XOffset("metrica:N"),
                y=alt.Y("pct:Q", title="% de citas", scale=alt.Scale(domain=[0, 100])),
                color=alt.Color(
                    "metrica:N", title=None,
                    scale=alt.Scale(domain=["literales", "con soporte"],
                                    range=[COLOR_LITERAL, COLOR_CON_SOPORTE]),
                    legend=alt.Legend(orient="top"),
                ),
            )
            barras = base.mark_bar(size=22, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
                tooltip=[alt.Tooltip("modelo:N"), alt.Tooltip("protocolo:N"),
                         alt.Tooltip("metrica:N", title="citas"),
                         alt.Tooltip("pct:Q", title="%", format=".0f")],
            )
            etiquetas = base.mark_text(dy=-7, fontSize=12, color="#8a8984").encode(
                text=alt.Text("pct:Q", format=".0f"),
            )
            mostrar_grafico(
                alt.layer(barras, etiquetas).properties(height=200, width=150).facet(
                    column=alt.Column("modelo:N", title=None,
                                      header=alt.Header(labelFontSize=13, labelColor="#8a8984")),
                ),
                alto=None,
            )

    with der:
        st.markdown("**Sellos del Auditor sobre los análisis de los Detectives**")
        st.caption("El Auditor no opina: comprueba cifras y afirmaciones. Cada barra es el modelo que audita (revisa los análisis del otro).")
        asegurar_esquema_verificaciones(conectar_db())
        relaciones = query_df("""
            select modelo_auditor as auditor, sello as relacion, count(*) as n
            from verificaciones
            where version_auditor = %s
            group by 1, 2
        """, (VERSION_AUDITOR,))
        if not relaciones.empty:
            # Apilo yo las barras (x0..x1) para poder centrar el número de cada
            # tramo: dejar que Altair apile el texto lo pegaba al borde.
            orden = list(COLORES_SELLO)
            relaciones["n"] = relaciones["n"].astype(int)
            relaciones["relacion"] = pd.Categorical(relaciones["relacion"], categories=orden, ordered=True)
            relaciones = relaciones.sort_values(["auditor", "relacion"])
            relaciones["x1"] = relaciones.groupby("auditor")["n"].cumsum()
            relaciones["x0"] = relaciones["x1"] - relaciones["n"]
            relaciones["centro"] = (relaciones["x0"] + relaciones["x1"]) / 2
            relaciones["relacion"] = relaciones["relacion"].astype(str)
            base = alt.Chart(relaciones).encode(
                y=alt.Y("auditor:N", title=None, sort=["claude", "gemini", "groq"]),
                color=alt.Color(
                    "relacion:N", title=None,
                    scale=alt.Scale(domain=orden, range=list(COLORES_SELLO.values())),
                    legend=alt.Legend(orient="top"),
                ),
            )
            barras = base.mark_bar(size=26, stroke="white", strokeWidth=2).encode(
                x=alt.X("x0:Q", title="auditorías", axis=alt.Axis(tickMinStep=1, format="d")), x2="x1:Q",
                tooltip=[alt.Tooltip("auditor:N"), alt.Tooltip("relacion:N"), alt.Tooltip("n:Q", title="auditorías")],
            )
            # color=alt.value: sin esto el texto hereda el color de su barra y no se ve
            numeros = base.mark_text(fontSize=13, fontWeight="bold").encode(
                x=alt.X("centro:Q"), color=alt.value("white"),
                text=alt.condition(alt.datum.n >= 3, alt.Text("n:Q"), alt.value("")),
            )
            mostrar_grafico(alt.layer(barras, numeros), alto=150)
        else:
            st.caption("Todavía no hay sellos: el Auditor aún no ha verificado ningún análisis.")

        historico = query_df("""
            select count(*) filter (where respuesta_llm->>'relacion_con_veredicto_detective' = 'EMPEORA') as empeora,
                   count(*) as total
            from auditorias where respuesta_llm ? 'relacion_con_veredicto_detective'
        """).iloc[0]
        if historico.total:
            st.caption(
                f"Histórico del Auditor v1 (retirado): daba su propio veredicto y declaraba que empeoraba el del "
                f"Detective en {int(historico.empeora)} de {int(historico.total)} auditorías, también con sus "
                f"propios análisis (la etiqueta exagera: su veredicto real fue más bajo en menos casos). Por eso el Auditor actual no opina: verifica."
            )

        acuerdo = query_df("""
            with ult as (
                select distinct on (empresa_id, modelo_llm)
                       empresa_id, modelo_llm,
                       respuesta_llm->>'veredicto_preliminar' as v
                from auditorias
                where veredicto is not null
                  and respuesta_llm ? 'veredicto_preliminar'
                  and modelo_llm in ('claude', 'gemini')
                order by empresa_id, modelo_llm, fecha_analisis desc
            )
            select count(*) as empresas,
                   count(*) filter (where c.v = g.v) as coinciden
            from ult c
            join ult g
              on c.empresa_id = g.empresa_id
             and c.modelo_llm = 'claude' and g.modelo_llm = 'gemini'
        """).iloc[0]
        if acuerdo.empresas:
            st.metric(
                "Claude y Gemini coinciden en el veredicto",
                f"{int(acuerdo.coinciden)} de {int(acuerdo.empresas)} "
                f"({100 * acuerdo.coinciden / acuerdo.empresas:.0f}%)",
            )


@st.cache_data(ttl=300)
def _contexto_sector() -> list:
    """El contexto de sector (ver contexto_sector.py), cacheado 5 min: solo cambia
    cuando corre una pasada del orquestador."""
    import contexto_sector
    return contexto_sector.leer_panorama(conectar_db())


def _pct_signo(x) -> str:
    return "s/d" if x is None else f"{100 * x:+.1f}%"


def vista_sectores():
    """
    Contexto de sector de las candidatas: cómo va el ETF de su sector frente al
    Russell 2000 y qué titulares ha habido del tema. Es información para orientarse,
    no un análisis: los agentes no la ven, no cuenta en el score y no es una
    recomendación. Las small caps casi no tienen prensa, pero su sector sí.
    """
    st.subheader("🌐 Contexto de sector")
    st.caption(
        "Cómo se mueve el sector de cada candidata y qué se está diciendo del tema. Es solo "
        "información para orientarte: los agentes no ven nada de esto, no cuenta en el score "
        "y no es una recomendación."
    )

    try:
        panorama = _contexto_sector()
    except Exception as e:
        st.error(f"No pude cargar el contexto de sector: {e}")
        return

    if not panorama:
        st.info("Todavía no hay sectores con candidatas o aún no se ha corrido el contexto. "
                "Se actualiza en cada pasada del orquestador, o a mano con `python contexto_sector.py`.")
        return

    for s in panorama:
        with st.expander(f"{s['nombre']} · {len(s['candidatas'])} candidata(s)", expanded=len(s["candidatas"]) >= 3):
            st.markdown("**Candidatas:** " + ", ".join(f"`{t}` ({sc}/40)" for t, sc in s["candidatas"]))

            mov = s["movimiento"]
            if mov is None:
                st.caption("Este grupo no tiene un ETF de referencia propio.")
            elif all(v["etf"] is None for v in mov.values()):
                st.caption(f"Aún no hay precios guardados de {s['etf']}.")
            else:
                columnas = st.columns(len(mov))
                for col, (horizonte, v) in zip(columnas, mov.items()):
                    col.metric(
                        f"{s['etf']} · {horizonte}", _pct_signo(v["etf"]),
                        delta=None if v["dif"] is None else f"{100 * v['dif']:+.1f} pts vs IWM",
                    )
                st.caption(f"Movimiento del ETF {s['etf']} frente al Russell 2000 (IWM). "
                           f"Precios hasta {s['precios_hasta']}.")

            if not s["titulares"]:
                st.caption("Sin titulares guardados todavía de este sector.")
            else:
                st.markdown("**Titulares recientes**")
                for t in s["titulares"]:
                    fecha = f"{t['fecha']:%d/%m}" if t["fecha"] else "s/f"
                    origen = {"yahoo": "Yahoo (ETF del sector)", "google_news": "Google News (tema general)"}.get(t["origen"], t["origen"])
                    st.markdown(f"- {fecha} · [{sin_latex(t['titular'])}]({t['enlace']}) — {t['fuente'] or 's/f'} · _{origen}_")
                st.caption("Los de Google News son titulares generales del tema y pueden traer ruido. Pulsa el enlace "
                           "para leerlos en su fuente: aquí solo guardo el titular.")


def seguimiento_activado() -> bool:
    import seguimiento_senales
    return seguimiento_senales.activado()


@st.cache_data(ttl=300)
def _seguimiento() -> dict:
    """El cálculo completo del seguimiento (ver seguimiento_senales.py),
    cacheado 5 min: los precios solo cambian cuando corre la actualización."""
    import seguimiento_senales
    return seguimiento_senales.cargar_seguimiento(conectar_db())


def vista_seguimiento():
    """
    La cartera de análisis: cada empresa que algún agente marcó MUY_INTERESANTE,
    con el precio que tenía ese día y cómo evoluciona después. La tesis es de
    largo plazo (que la empresa crezca y su acción se multiplique a lo largo de
    un año o más), así que lo que se enseña es sencillo: precio del análisis,
    precio hoy, recorrido y cuánto lleva del año. La comparación con el
    Russell 2000, que sí es una lectura de finanzas, queda al fondo.
    """
    import seguimiento_senales as ss

    st.subheader("🎯 Seguimiento de análisis")
    st.caption(
        "Cada empresa que algún agente marcó como MUY_INTERESANTE, con el precio que tenía el día "
        "del análisis y cómo evoluciona después. La tesis es a un año o más: una empresa que se "
        "duplica es x2.0. Se cuenta una sola vez por empresa, la primera vez que salió MUY_INTERESANTE."
    )

    try:
        datos = _seguimiento()
    except Exception as e:
        st.error(f"No pude calcular el seguimiento: {e}")
        return

    if datos["precios_hasta"] is None or not datos["cartera"]:
        st.info(
            "Todavía no hay precios guardados. Se descargan con "
            "`python seguimiento_senales.py --actualizar` (y el orquestador lo hace en cada pasada)."
        )
        return

    cartera = sorted(datos["cartera"], key=lambda c: c["fecha"])
    c1, c2, c3 = st.columns(3)
    c1.metric("Empresas en la cartera", f"{len(cartera)}")
    c2.metric("Más antiguo (plazo 365 d)", f"{max(c['dias_calendario'] for c in cartera)} días")
    c3.metric("Precios hasta", f"{datos['precios_hasta']:%d/%m/%Y}")
    if datos["sin_precios"]:
        st.warning(
            f"{len(datos['sin_precios'])} empresas no tienen precios en Yahoo (¿dejaron de cotizar?) "
            "y no se pueden seguir."
        )

    def modelos(c):
        return "los dos" if c["ambos"] else c["modelos"][0]

    tabla = pd.DataFrame([{
        "ticker": c["ticker"], "empresa": c.get("nombre"), "análisis": c["fecha"], "la dieron": modelos(c),
        "precio del análisis": c["precio_senal"], "precio hoy": c["precio_actual"],
        "cambio": 100 * c["retorno"], "veces": c["multiplo"],
        "máx.": 100 * c["max_subida"], "mín.": 100 * c["max_caida"],
        "días": c["dias_calendario"], "del año": 100 * c["progreso_anio"],
    } for c in cartera])
    pct = st.column_config.NumberColumn(format="%+.1f%%")
    st.dataframe(
        tabla, use_container_width=True, hide_index=True,
        column_config={
            "precio del análisis": st.column_config.NumberColumn(format="$%.2f"),
            "precio hoy": st.column_config.NumberColumn(format="$%.2f"),
            "cambio": pct, "máx.": pct, "mín.": pct,
            "veces": st.column_config.NumberColumn("veces", format="x%.2f", help="Precio de hoy dividido entre el del análisis"),
            "del año": st.column_config.ProgressColumn("del año", min_value=0, max_value=100, format="%d%%",
                                                       help="Cuánto lleva de los 12 meses desde el análisis"),
        },
    )
    st.caption(
        "Máx. y mín.: lo más alto y lo más bajo que llegó a cotizar desde el análisis, respecto al precio de ese "
        "día. Un análisis de hace un par de días todavía no significa nada: mira la columna «del año»."
    )

    st.markdown("**¿Es la empresa o es su sector?**")
    st.caption(
        "Cada empresa frente al ETF de su sector (y al Russell 2000) en el mismo periodo exacto, desde el día "
        "del análisis. Si la acción sube pero su sector sube lo mismo, el mérito no es de la empresa. "
        "Describe lo que ya pasó; no predice nada. El sector sale del código SIC de la SEC."
    )
    filas_sector = [c for c in cartera if c.get("vs_sector")]
    if not filas_sector:
        st.info("Todavía no hay precios de los ETFs de sector para comparar (los baja contexto_sector.py en cada pasada).")
    else:
        sector_df = pd.DataFrame([{
            "ticker": c["ticker"], "sector": c["sector"], "ETF": c["etf"],
            "empresa": 100 * c["vs_sector"]["retorno"],
            "su sector": 100 * c["vs_sector"]["retorno_sector"],
            "diferencia": 100 * c["vs_sector"]["exceso_sector"],
            "IWM": None if c["vs_sector"]["retorno_iwm"] is None else 100 * c["vs_sector"]["retorno_iwm"],
            "lectura": ss.lectura_frente_al_sector(c["vs_sector"]["exceso_sector"]),
            "días": c["vs_sector"]["dias"],
        } for c in filas_sector])
        pct_s = st.column_config.NumberColumn(format="%+.1f%%")
        st.dataframe(
            sector_df, use_container_width=True, hide_index=True,
            column_config={"empresa": pct_s, "su sector": pct_s, "IWM": pct_s,
                           "diferencia": st.column_config.NumberColumn("diferencia (pts)", format="%+.1f")},
        )
        sin_etf = len(cartera) - len(filas_sector)
        if sin_etf:
            st.caption(f"{sin_etf} empresas sin comparación: sin ETF de referencia para su sector o sin precios.")

    st.markdown("**Cómo evoluciona cada una desde su análisis** (100 = el precio el día del análisis)")
    lineas = pd.DataFrame([
        {"ticker": c["ticker"], "dia": d, "indice": v} for c in cartera for d, v in c["serie"]
    ])
    destacada = st.selectbox(
        "Resaltar una empresa", ["(ninguna)"] + [c["ticker"] for c in cartera], index=0,
    )
    lineas["resaltada"] = lineas["ticker"] == destacada
    base = alt.Chart(lineas).encode(
        x=alt.X("dia:Q", title="días desde el análisis (365 = un año)",
                scale=alt.Scale(domain=[0, 365]), axis=alt.Axis(values=[0, 91, 182, 273, 365])),
        y=alt.Y("indice:Q", title="precio (100 = día del análisis)", scale=alt.Scale(zero=False)),
        detail="ticker:N",
        tooltip=[alt.Tooltip("ticker:N"), alt.Tooltip("dia:Q", title="día"),
                 alt.Tooltip("indice:Q", title="índice", format=".0f")],
    )
    resto = base.transform_filter(alt.datum.resaltada == False).mark_line(  # noqa: E712
        strokeWidth=1.2, opacity=0.45, color="#2a78d6")
    foco = base.transform_filter(alt.datum.resaltada == True).mark_line(  # noqa: E712
        strokeWidth=3, color="#eb6834")
    cien = alt.Chart(pd.DataFrame({"y": [100]})).mark_rule(color="#8a8984", strokeDash=[4, 4]).encode(y="y:Q")
    mostrar_grafico(alt.layer(cien, resto, foco), alto=320)

    if destacada != "(ninguna)":
        c = next(c for c in cartera if c["ticker"] == destacada)
        serie = pd.DataFrame(datos["precios"][destacada], columns=["fecha", "precio"])
        serie["fecha"] = pd.to_datetime(serie["fecha"])
        st.markdown(f"**{destacada}: precio de cierre**")
        precio = alt.Chart(serie).mark_line(strokeWidth=2, color="#2a78d6").encode(
            x=alt.X("fecha:T", title=None, axis=alt.Axis(format="%d %b")),
            y=alt.Y("precio:Q", title="USD", scale=alt.Scale(zero=False), axis=alt.Axis(format="$.2f")),
            tooltip=[alt.Tooltip("fecha:T", format="%d %b %Y"), alt.Tooltip("precio:Q", format="$.2f")],
        )
        nivel = alt.Chart(pd.DataFrame({"y": [c["precio_senal"]]})).mark_rule(
            color="#eb6834", strokeDash=[5, 4]).encode(y="y:Q")
        dia = alt.Chart(pd.DataFrame({"x": [pd.Timestamp(c["fecha"])]})).mark_rule(
            color="#eb6834").encode(x="x:T")
        mostrar_grafico(alt.layer(precio, nivel, dia), alto=240)
        st.caption(
            f"La línea naranja marca el análisis ({c['fecha']:%d/%m/%Y}, a ${c['precio_senal']:.2f}). "
            f"Hoy: ${c['precio_actual']:.2f} ({c['multiplo']:.2f} veces el precio del análisis)."
        )

    with st.expander("Lectura avanzada: ¿lo hace mejor o peor que el mercado? (Russell 2000)"):
        st.caption(
            "Compara cada análisis con el IWM (ETF del Russell 2000) en el mismo periodo exacto: el exceso es "
            "el retorno de la empresa menos el del IWM. A unas semanas de un análisis esto dice poco de una tesis "
            "a un año; se enseña por completitud y porque con el tiempo será la lectura más honesta."
        )
        modo = st.radio(
            "Qué análisis", ["Por veredicto de cada modelo", "Consenso Claude + Gemini (último análisis)"],
            horizontal=True,
        )
        medidas = datos["consenso"] if modo.startswith("Consenso") else datos["por_senal"]
        resumen = pd.DataFrame(ss.resumen_por_grupo(medidas))
        if resumen.empty:
            st.info("Todavía no hay análisis con unos días de recorrido para comparar.")
        else:
            def pct_col(col):
                return resumen[col].map(lambda x: None if x is None or pd.isna(x) else 100 * x)

            avanzada = pd.DataFrame({
                "grupo": resumen["veredicto"], "análisis": resumen["n"],
                "días (media)": resumen["dias_medios"].round(0),
                "exceso medio": pct_col("exceso_medio"), "exceso mediano": pct_col("exceso_mediano"),
                "bate al IWM": 100 * resumen["pct_bate_iwm"],
                "1 mes": pct_col("exceso_1m"), "n 1m": resumen["n_1m"],
                "3 meses": pct_col("exceso_3m"), "n 3m": resumen["n_3m"],
            })
            f = st.column_config.NumberColumn(format="%+.1f%%")
            st.dataframe(
                avanzada, use_container_width=True, hide_index=True,
                column_config={"exceso medio": f, "exceso mediano": f, "1 mes": f, "3 meses": f,
                               "bate al IWM": st.column_config.NumberColumn(format="%.0f%%")},
            )

    st.caption(
        "Límites: el veredicto es el real del modelo (no la etiqueta ALUCINACION). Los precios van ajustados "
        "por splits y dividendos. Las empresas que dejan de cotizar quedan fuera. Los análisis de julio y "
        "septiembre se hicieron con otros prompts y otros modelos, así que no son comparables con los de ahora."
    )


def vista_chat(ticker: str, modelo: str):
    st.subheader(f"💬 Chat sobre {ticker}")
    st.caption(
        "El chat ve lo mismo que el Detective: scores, insiders, MD&A y "
        "veredictos. No pasa por el verificador de citas — para el "
        "veredicto oficial, mira la ficha de la empresa."
    )

    # Historial por ticker: si cambio de empresa, empiezo conversación nueva
    clave = f"chat_{ticker}"
    if clave not in st.session_state:
        st.session_state[clave] = []

    conn = conectar_db()
    sistema = construir_contexto_chat(conn, ticker)
    if sistema is None:
        st.error(f"{ticker} no está en la base de datos")
        return

    for msg in st.session_state[clave]:
        with st.chat_message(msg["role"]):
            st.markdown(sin_latex(msg["content"]))

    pregunta = st.chat_input("Pregunta lo que quieras sobre esta empresa...")
    if pregunta:
        st.session_state[clave].append({"role": "user", "content": pregunta})
        with st.chat_message("user"):
            st.markdown(sin_latex(pregunta))

        mensajes = (
            [{"role": "system", "content": sistema}]
            + st.session_state[clave]
        )
        with st.chat_message("assistant"):
            with st.spinner(f"Pensando ({modelo})..."):
                t0 = time.time()
                try:
                    respuesta = chat_claude(mensajes) if modelo == "claude" else chat_gemini(mensajes)
                    registrar_llamada_llm(
                        origen="chat", modelo=modelo, ticker=ticker,
                        tokens_entrada=getattr(respuesta, "tokens_entrada", None),
                        tokens_salida=getattr(respuesta, "tokens_salida", None),
                        segundos=time.time() - t0, exito=True,
                    )
                except Exception as e:
                    registrar_llamada_llm(
                        origen="chat", modelo=modelo, ticker=ticker,
                        segundos=time.time() - t0, exito=False, tipo_error=describir_error(e),
                    )
                    respuesta = f"Error llamando a {modelo}: {e}"
            st.markdown(sin_latex(respuesta))
        st.session_state[clave].append({"role": "assistant", "content": respuesta})


# ---------- estructura principal ----------

def main():
    cabecera()

    with st.sidebar:
        st.markdown("### Navegación")
        vistas = ["📊 Panorama", "🏆 Candidatas", "🌐 Sectores", "🔎 Empresa", "💬 Chat", "📈 Observabilidad"]
        if seguimiento_activado():
            # Vista personal, apagada por defecto (ver seguimiento_senales.activado)
            vistas.insert(4, "🎯 Seguimiento")
        vista = st.radio("Vista", vistas, label_visibility="collapsed")

        ticker = None
        modelo = "claude"
        if vista in ("🔎 Empresa", "💬 Chat"):
            # Ofrezco primero las candidatas con mejor score — que son
            # las que de verdad interesa mirar — pero cualquier empresa
            # de la BD se puede escribir a mano.
            interesantes = query_df(
                """
                select e.ticker
                from auditorias a join empresas e on e.id = a.empresa_id
                where a.veredicto is null
                order by a.score_total desc
                limit 200
                """
            )
            opciones = interesantes["ticker"].tolist() if not interesantes.empty else []
            ticker = st.selectbox(
                "Empresa (ordenadas por score)", opciones,
                index=0 if opciones else None,
                accept_new_options=True,
            )

        if vista == "💬 Chat":
            modelo = st.radio("Modelo del chat", ["claude", "gemini"], horizontal=True)

        st.divider()
        if st.button("Probar alerta de Telegram"):
            ok = enviar_telegram("🦄 SmallCap Hunter: prueba de alerta desde el dashboard")
            if ok:
                st.success("Enviada — mira tu Telegram")
            else:
                st.warning(
                    "No se envió. ¿TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID están en el entorno?"
                )
        st.caption("Los avisos automáticos los mandan detective.py y auditor.py al terminar cada análisis.")

    if vista == "📊 Panorama":
        vista_panorama()
    elif vista == "🏆 Candidatas":
        vista_candidatas()
    elif vista == "🌐 Sectores":
        vista_sectores()
    elif vista == "🔎 Empresa" and ticker:
        vista_empresa(ticker)
    elif vista == "🎯 Seguimiento" and seguimiento_activado():
        vista_seguimiento()
    elif vista == "💬 Chat" and ticker:
        vista_chat(ticker, modelo)
    elif vista == "📈 Observabilidad":
        vista_observabilidad()
    else:
        st.info("Selecciona una empresa en la barra lateral.")


if __name__ == "__main__":
    main()
