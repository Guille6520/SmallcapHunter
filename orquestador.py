"""
orquestador.py — el sistema completo corriendo solo, de la ingesta al
Telegram, sin que nadie tenga que ir empresa por empresa.

Filosofía: los scripts de ingesta y de scoring NO se tocan — el
orquestador los ejecuta como subprocesos, en el mismo orden en que los
lanzarías a mano (carga de Form 4, mercado, Capa 1, Capa 2, 10-Q, 8-K y
13D/G). La única pieza que sí cambia es la
fase de agentes: desde que existe grafo_capa3.py, la pasada de 48h ya
no encadena `detective.py` x2 + `auditor.py` como tres subprocesos
sueltos — invoca el grafo de LangGraph una vez por ticker (ver
ejecutar_grafo_paso más abajo), que corre los dos Detectives en
paralelo y el Auditor cruzado en fan-in. La lógica de cuotas (qué
modelo se retira del resto de la pasada) sigue viviendo aquí, no en el
grafo: el grafo no sabe nada de "pasadas", solo de un ticker.

La condición de disparo es lo importante. Re-analizar una empresa sin
datos nuevos quema cuota gratuita para producir el mismo veredicto,
así que el Detective solo se lanza si:
  - la empresa supera el corte de Capa 2, Y
  - nunca fue analizada, O hay datos nuevos desde el último análisis
    (un Form 4 de compra nuevo o un evento 8-K registrado después)

Protección de cuotas (Gemini gratuito tiene límite diario; Claude es de
pago y no tiene tope de cuota, pero sí cuesta dinero por llamada): tope
de empresas por pasada (max_analisis_por_pasada) y
pausa entre análisis (pausa_llm_segundos), ambos en la tabla
configuracion. Si una pasada deja empresas pendientes, caerán en la
siguiente — el sistema es de 48h, no de tiempo real. Además, la pasada se
recorta a lo que cabe en la cuota gratuita de Gemini del día (cuota_gemini.py).

Cada pasada empieza con una copia de seguridad de la base (si toca, backup_db.py),
guarda la foto de cambios justo después de puntuar y termina con el seguimiento
personal (solo si está activado), el contexto de sector y la revisión de alertas.

Cómo usarlo:
  # Una pasada completa ahora mismo:
  python orquestador.py

  # Solo la fase de agentes (si la ingesta ya está fresca):
  python orquestador.py --solo-agentes

  # Pasada completa + re-descarga XBRL de todas las activas (lenta,
  # solo tiene sentido tras cierre de trimestre):
  python orquestador.py --completo

  # Revisión de salud (errores, cuota, gasto, calidad) a mano:
  python alertas.py --enviar

  # Modo servicio: una pasada cada N horas (scheduler_horas de la
  # tabla configuracion, 48 por defecto), hasta que lo pares con Ctrl+C:
  python orquestador.py --daemon
"""

import os
import sys
import json
import time
import logging
import argparse
import subprocess
from datetime import datetime

import psycopg2
from dotenv import load_dotenv

# Cargo el .env de la carpeta si existe — así las claves no dependen de
# pegarlas a mano en cada sesión nueva de PowerShell.
load_dotenv()

from notificador_telegram import enviar_telegram
import cuota_gemini
from ingesta_10q import asegurar_columnas as asegurar_columnas_mda
from interruptores import auditor_encendido
from verificador_citas import VERSION_PROTOCOLO
from verificaciones import VERSION_AUDITOR, asegurar_esquema as asegurar_esquema_verificaciones

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger(__name__)

DB_CONFIG = {
    "host":     os.getenv("DB_HOST", "127.0.0.1"),
    "port":     os.getenv("DB_PORT", "5434"),
    "dbname":   os.getenv("DB_NAME", "smallcap_hunter"),
    "user":     os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

# Carpeta del proyecto. Los pasos se lanzan por su nombre de archivo (relativo), así que
# se ejecutan con esta carpeta como directorio de trabajo: si el orquestador se arranca
# desde otro sitio (el programador de tareas de Windows, un servicio), no fallan todos.
RAIZ_PROYECTO = os.path.dirname(os.path.abspath(__file__))

# Con cuántos tickers de mercado se conforma una pasada normal. El
# refresh completo de ~10.000 tickers a 0.6s/ticker son casi 2 horas —
# eso es para el modo --completo, no para el goteo de cada 48h.
LIMITE_MERCADO_PASADA_NORMAL = 800

# Fallos seguidos de un mismo modelo antes de retirarlo del resto de la
# pasada. Un fallo suelto (un 503 de Gemini, un JSON mal formado de
# Nemotron) no es cuota agotada: en la pasada del 24-sep dos fallos
# sueltos sacaron a los dos modelos y 6 de 10 empresas quedaron sin tocar.
FALLOS_SEGUIDOS_PARA_RETIRAR = 3

# Reintentos de una auditoría que no llegó a guardarse: tras este número
# de llamadas fallidas del Auditor sobre un mismo ticker en los últimos 7
# días, dejo de reintentar. Sin tope, un ticker cuyo JSON sale siempre
# roto (o cuyo texto desborda el contexto) gastaría llamadas en cada pasada.
MAX_FALLOS_AUDITORIA_7D = 3

# Lo mismo para el Detective: tras este número de fallos de un MISMO modelo con un
# mismo ticker en los últimos 7 días, dejo de reintentar. Sin tope, un ticker cuyo
# texto desborda el contexto o cuyo JSON sale siempre roto gastaría una llamada de
# pago en cada pasada, para siempre. Los 429 y los 503 no cuentan (ver abajo).
MAX_FALLOS_DETECTIVE_7D = 3

# Tiempo máximo de un subproceso. Sin esto, un script colgado (un yfinance que no
# contesta, una descarga de la SEC que se queda a medias) bloquea la pasada, y con
# --daemon el sistema entero, para siempre y sin avisar. Los topes son holgados a
# propósito: la ingesta de mercado en lote y el XBRL completo tardan, pero no horas
# sin parar. Al saltar el tope, el subproceso se mata y el paso cuenta como fallido.
TIMEOUT_PASO_SEGUNDOS = 4 * 3600
TIMEOUT_GRAFO_SEGUNDOS = 20 * 60    # un ticker: dos Detectives y las auditorías

# Pasos no críticos que fallaron en la pasada en curso. Un paso no crítico que falla
# no para nada, y por eso mismo nadie se entera: aquí se anotan para que la revisión
# de alertas del final los cuente en su único mensaje.
PASOS_FALLIDOS = []


def conectar_db():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.autocommit = False
    return conn


def leer_configuracion_orquestador(conn) -> dict:
    cur = conn.cursor()
    try:
        cur.execute(
            "select clave, valor from configuracion where clave in "
            "('score_minimo_llm', 'max_analisis_por_pasada', "
            "'pausa_llm_segundos', 'scheduler_horas', 'gemini_limite_diario', 'auditor_activo')"
        )
        valores = dict(cur.fetchall())
        return {
            "corte": int(valores.get("score_minimo_llm", 25)),
            "max_analisis": int(valores.get("max_analisis_por_pasada", 10)),
            "pausa_llm": int(valores.get("pausa_llm_segundos", 20)),
            "horas": int(valores.get("scheduler_horas", 48)),
            # 0 = sin límite (cuenta de Gemini con facturación)
            "gemini_limite": int(valores.get("gemini_limite_diario", cuota_gemini.LIMITE_DIARIO_POR_DEFECTO)),
            # Encendido salvo que la tabla diga lo contrario: ver interruptores.py
            "auditor_activo": auditor_encendido(valores.get("auditor_activo")),
        }
    finally:
        cur.close()


def ejecutar_paso(nombre: str, argumentos: list, critico: bool) -> bool:
    """
    Lanzo un script del pipeline como subproceso con el mismo Python
    que me está ejecutando a mí. Elegí subprocesos y no imports a
    propósito: cada script mantiene sus logs y su argparse tal cual,
    y un fallo en uno no corrompe el estado en memoria de los demás.
    """
    comando = [sys.executable] + argumentos
    log.info(f">>> {nombre}: {' '.join(argumentos)}")
    inicio = time.time()

    try:
        codigo = subprocess.run(comando, timeout=TIMEOUT_PASO_SEGUNDOS, cwd=RAIZ_PROYECTO).returncode
    except subprocess.TimeoutExpired:
        log.error(f">>> {nombre}: pasó de {TIMEOUT_PASO_SEGUNDOS // 3600} h sin terminar — lo mato")
        codigo = "timeout"
    minutos = (time.time() - inicio) / 60

    if codigo != 0:
        if critico:
            log.error(f">>> {nombre} FALLÓ (código {codigo}) — aborto la pasada")
            return False
        log.warning(f">>> {nombre} falló (código {codigo}) — sigo, no es crítico")
        PASOS_FALLIDOS.append(nombre)
        return True

    log.info(f">>> {nombre} terminado en {minutos:.1f} min")
    return True


def ejecutar_grafo_paso(ticker: str, modelos: list) -> dict:
    """
    Como ejecutar_paso, pero para grafo_capa3.py: a diferencia de los
    demás pasos, necesito leer su resultado (qué Detective falló en
    concreto), no solo si el subproceso terminó bien — así
    modelos_caidos puede seguir retirando UN modelo del resto de la
    pasada en vez de asumir que fallo total = los dos.

    Sigo lanzándolo como subproceso (no como import) por la misma razón
    que ejecutar_paso: un fallo aquí no debe corromper el estado en
    memoria del orquestador. La única diferencia es que capturo stdout
    para parsear la línea RESULTADO_JSON que imprime grafo_capa3.py al
    terminar — el resto de su salida (logs de detective.py/auditor.py,
    que grafo_capa3.py hereda vía import) la reenvío tal cual.
    """
    comando = [sys.executable, "grafo_capa3.py", "--ticker", ticker, "--modelos", ",".join(modelos)]
    log.info(f">>> grafo capa3 {ticker}: modelos={modelos}")
    inicio = time.time()

    try:
        resultado = subprocess.run(comando, capture_output=True, text=True, timeout=TIMEOUT_GRAFO_SEGUNDOS,
                                   cwd=RAIZ_PROYECTO)
    except subprocess.TimeoutExpired:
        # Mismo tratamiento que un fallo del grafo: asumo que no salió ningún modelo
        # y la pasada sigue con la siguiente empresa en vez de quedarse colgada.
        log.error(f">>> grafo capa3 {ticker}: pasó de {TIMEOUT_GRAFO_SEGUNDOS // 60} min — lo mato")
        exitos = {modelo: False for modelo in modelos}
        exitos["auditorias_guardadas"] = 0
        return exitos
    minutos = (time.time() - inicio) / 60

    salida = resultado.stdout or ""
    for linea in salida.splitlines():
        print(linea)
    if resultado.stderr:
        for linea in resultado.stderr.splitlines():
            print(linea)

    resumen = None
    for linea in salida.splitlines():
        if linea.startswith("RESULTADO_JSON: "):
            try:
                resumen = json.loads(linea[len("RESULTADO_JSON: "):])
            except json.JSONDecodeError:
                pass

    if resultado.returncode != 0 or resumen is None:
        log.warning(
            f">>> grafo capa3 {ticker} FALLÓ (código {resultado.returncode}) "
            "o no devolvió resumen — asumo que fallaron todos los modelos pedidos"
        )
        exitos = {modelo: False for modelo in modelos}
        exitos["auditorias_guardadas"] = 0
        return exitos

    log.info(f">>> grafo capa3 {ticker} terminado en {minutos:.1f} min")
    exitos = {}
    if "claude" in modelos:
        exitos["claude"] = resumen.get("detective_claude_ok", False)
    if "gemini" in modelos:
        exitos["gemini"] = resumen.get("detective_gemini_ok", False)
    exitos["auditorias_guardadas"] = resumen.get("auditorias_guardadas", 0)
    return exitos


def empresas_que_necesitan_analisis(conn, corte: int, limite: int) -> list:
    """
    El corazón del orquestador: qué empresas merecen LLM en esta pasada,
    y qué modelos les faltan.

    La granularidad es POR MODELO, no por empresa. La lección vino de
    una pasada real: Gemini agotó su cuota diaria a mitad, varias
    empresas se quedaron solo con el voto del otro modelo, y la versión anterior
    (que miraba "¿hay algún análisis?") las habría dado por completas
    para siempre. Ahora cada modelo tiene su propia condición: le toca
    si nunca analizó la empresa o si hay datos nuevos (Form 4 de compra,
    evento 8-K o texto de un 10-Q nuevo) desde SU último análisis. Del 10-Q
    miro solo el trimestre más reciente con texto, que es el que lee el
    Detective: corregir uno antiguo no obliga a repetir nada.

    Identifico los análisis del Detective por su firma en el JSON
    (veredicto_preliminar) — así no los confundo con las filas de
    scoring (veredicto NULL) ni con las del Auditor.

    También le toca si su último análisis es de un protocolo anterior
    (prompt y verificador de citas más antiguos, ver VERSION_PROTOCOLO):
    las filas sin marca cuentan como versión 1. Las filas viejas no se
    borran -- el análisis nuevo se guarda al lado y pasa a ser el último.

    Las que no tienen texto de ningún 10-Q se quedan fuera: el Detective no
    puede leerlas, y si entraran ocuparían sitio en la pasada y reservarían
    cuota de Gemini que les falta a las demás (pasó con VIRC el 24-dic).

    Devuelvo [(empresa_id, ticker, score, [modelos_pendientes]), ...].
    """
    cur = conn.cursor()
    try:
        cur.execute(
            """
            with detectives as (
                select distinct on (empresa_id, modelo_llm)
                       empresa_id, modelo_llm,
                       fecha_analisis as ultima,
                       coalesce((respuesta_llm->>'version_protocolo')::int, 1) as version
                from auditorias
                where veredicto is not null
                  and respuesta_llm ? 'veredicto_preliminar'
                order by empresa_id, modelo_llm, fecha_analisis desc
            ),
            candidatas as (
                select e.id, e.ticker, max(a.score_total) as score
                from empresas e
                join auditorias a
                  on a.empresa_id = e.id
                 and a.veredicto is null
                 and a.score_total >= %s
                group by e.id, e.ticker
            )
            select c.id, c.ticker, c.score, m.modelo,
                   exists (select 1 from metricas_trimestrales mt
                           where mt.empresa_id = c.id and mt.texto_mda is not null) as tiene_texto
            from candidatas c
            cross join (values ('claude'), ('gemini')) as m(modelo)
            left join detectives d
              on d.empresa_id = c.id and d.modelo_llm = m.modelo
            where (d.ultima is null
                   or d.version < %s
                   or exists (select 1 from eventos_8k ev
                              where ev.empresa_id = c.id
                                and ev.fecha_registro > d.ultima)
                   or exists (select 1 from insider_transactions it
                              where it.empresa_id = c.id
                                and it.tipo_transaccion = 'P'
                                and it.fecha_registro > d.ultima)
                   or (select mt.texto_mda_fecha from metricas_trimestrales mt
                       where mt.empresa_id = c.id and mt.texto_mda is not null
                       order by mt.fecha_fin desc limit 1) > d.ultima)
              and (select count(*) from llm_calls l
                   where l.origen = 'detective' and not l.exito
                     and l.modelo = m.modelo
                     and coalesce(l.tipo_error, '') !~ '^(cuota_429|sobrecarga_503|429|50[34]|529)'
                     and l.ticker = c.ticker
                     and l.fecha > now() - interval '7 days') < %s
            order by c.score desc, c.id
            """,
            (corte, VERSION_PROTOCOLO, MAX_FALLOS_DETECTIVE_7D),
        )
        filas = cur.fetchall()
    finally:
        cur.close()

    # Agrupo por empresa conservando el orden por score, y aplico el
    # límite sobre EMPRESAS (no sobre filas modelo).
    resultado = []
    indice = {}
    sin_texto = []
    for empresa_id, ticker, score, modelo, tiene_texto in filas:
        if not tiene_texto:
            if ticker not in sin_texto:
                sin_texto.append(ticker)
            continue
        if empresa_id not in indice:
            if len(resultado) >= limite:
                continue
            indice[empresa_id] = len(resultado)
            resultado.append((empresa_id, ticker, score, []))
        resultado[indice[empresa_id]][3].append(modelo)
    if sin_texto:
        log.warning("Sin texto de ningún 10-Q, no las puedo analizar todavía: " + ", ".join(sin_texto))
    return resultado


def auditorias_pendientes(conn, corte: int, limite: int) -> list:
    """
    Tickers cuyo último análisis de algún Detective sigue sin auditoría del
    modelo opuesto. Existen porque la auditoría puede fallar sola (JSON
    cortado, 503, cuota) después de que el Detective ya guardó su análisis,
    y la condición de disparo de empresas_que_necesitan_analisis solo mira
    si falta el Detective: sin esto, esa auditoría quedaba sin hacer para
    siempre (el 14-oct quedaron 11 así).

    Solo candidatas por encima del corte, solo análisis del protocolo
    vigente (auditar una fila que la próxima pasada va a rehacer es tirar
    la llamada), solo si el 10-Q no ha cambiado desde que se escribió (el
    Auditor lo saltaría: se re-analiza, no se audita), y solo si el Auditor no ha fallado ya
    MAX_FALLOS_AUDITORIA_7D veces con ese ticker en 7 días. Los errores de
    cuota (429) y de proveedor saturado (503) no cuentan para ese tope: no
    son culpa del ticker, y contarlos lo dejaría una semana sin reintentos
    por haber agotado la cuota diaria o por una caída del proveedor.

    Devuelvo [(ticker, [modelos_de_detective_sin_auditar]), ...].
    """
    cur = conn.cursor()
    try:
        cur.execute(
            """
            with ultimos as (
                select distinct on (empresa_id, modelo_llm)
                       id, empresa_id, modelo_llm, fecha_analisis,
                       coalesce((respuesta_llm->>'version_protocolo')::int, 1) as version
                from auditorias
                where veredicto is not null
                  and respuesta_llm ? 'veredicto_preliminar'
                  and modelo_llm in ('claude', 'gemini')
                order by empresa_id, modelo_llm, fecha_analisis desc
            ),
            candidatas as (
                select e.id, e.ticker, max(a.score_total) as score
                from empresas e
                join auditorias a
                  on a.empresa_id = e.id
                 and a.veredicto is null
                 and a.score_total >= %s
                group by e.id, e.ticker
            )
            select c.ticker, u.modelo_llm
            from candidatas c
            join ultimos u on u.empresa_id = c.id
            where u.version >= %s
              and coalesce((select mt.texto_mda_fecha from metricas_trimestrales mt
                            where mt.empresa_id = u.empresa_id and mt.texto_mda is not null
                            order by mt.fecha_fin desc limit 1) <= u.fecha_analisis, true)
              and not exists (
                      select 1 from verificaciones v
                      where v.detective_auditoria_id = u.id
                        and v.modelo_auditor = case u.modelo_llm
                                                 when 'claude' then 'gemini'
                                                 else 'claude' end
                        and v.version_auditor = %s
                  )
              and (select count(*) from llm_calls l
                   where l.origen = 'auditor' and not l.exito
                     and coalesce(l.tipo_error, '') !~ '^(cuota_429|sobrecarga_503|429|50[34]|529)'
                     and l.ticker = c.ticker
                     and l.fecha > now() - interval '7 days') < %s
            order by c.score desc, c.id, u.modelo_llm
            """,
            (corte, VERSION_PROTOCOLO, VERSION_AUDITOR, MAX_FALLOS_AUDITORIA_7D),
        )
        filas = cur.fetchall()
    finally:
        cur.close()

    por_ticker = {}
    for ticker, modelo in filas:
        if ticker not in por_ticker and len(por_ticker) >= limite:
            continue
        por_ticker.setdefault(ticker, []).append(modelo)
    return list(por_ticker.items())


def recortar_por_cuota_gemini(conn, pendientes: list, limite: int, coste) -> tuple:
    """Deja solo lo que cabe en la cuota gratuita de Gemini que queda hoy.
    limite 0 = sin límite. Devuelve (las_que_caben, las_aplazadas)."""
    if not limite or not pendientes:
        return pendientes, []
    usadas = cuota_gemini.usadas_hoy(conn)
    restantes = max(limite - usadas, 0)
    caben, aplazadas = cuota_gemini.recortar_por_cuota(pendientes, restantes, coste)
    log.info(f"Cuota de Gemini hoy: {usadas} de {limite} usadas, quedan {restantes}; entran {len(caben)} de {len(pendientes)}")
    if aplazadas:
        log.warning("Aplazo por cuota de Gemini: " + ", ".join(str(p[1]) if len(p) > 2 else str(p[0]) for p in aplazadas))
    return caben, aplazadas


def fase_auditorias(config: dict) -> dict:
    """
    Reintenta las auditorías que se quedaron sin hacer (ver
    auditorias_pendientes). Lanza el grafo SIN Detectives (--modelos "")
    para que solo corra el Auditor sobre lo ya guardado: no se paga otro
    análisis para conseguir una auditoría.

    Si el Auditor no guarda nada FALLOS_SEGUIDOS_PARA_RETIRAR veces
    seguidas, paro la fase: lo normal es cuota agotada o proveedor caído,
    y seguir solo repetiría el mismo error.
    """
    if not config.get("auditor_activo"):
        log.info("Fase de auditorías: el Auditor está apagado (configuracion.auditor_activo) — nada que hacer")
        return {"auditadas": 0, "fallos": 0}

    conn = conectar_db()
    try:
        asegurar_esquema_verificaciones(conn)
        pendientes = auditorias_pendientes(conn, config["corte"], config["max_analisis"])
        pendientes, aplazadas = recortar_por_cuota_gemini(
            conn, pendientes, config.get("gemini_limite", 0),
            lambda p: cuota_gemini.llamadas_gemini_de_una_auditoria(p[1]),
        )
    finally:
        conn.close()

    if not pendientes:
        if aplazadas:
            log.warning(f"Fase de auditorías: {len(aplazadas)} pendientes, sin cuota de Gemini hoy — para la próxima pasada")
        else:
            log.info("Fase de auditorías: ninguna auditoría pendiente")
        return {"auditadas": 0, "fallos": 0}

    log.info(f"Fase de auditorías: {len(pendientes)} empresas con auditorías pendientes")
    auditadas, fallos, seguidos = 0, 0, 0

    for ticker, modelos_detective in pendientes:
        log.info(f"--- Auditando {ticker} (análisis sin auditar de: {modelos_detective}) ---")
        exitos = ejecutar_grafo_paso(ticker, [])
        guardadas = exitos.get("auditorias_guardadas", 0)
        time.sleep(config["pausa_llm"])

        if guardadas:
            auditadas += guardadas
            seguidos = 0
            continue

        fallos += 1
        seguidos += 1
        if seguidos >= FALLOS_SEGUIDOS_PARA_RETIRAR:
            log.warning(
                f"{seguidos} empresas seguidas sin auditoría guardada — corto la fase "
                "(probable cuota agotada o caída del proveedor). La siguiente pasada la retomará."
            )
            break

    return {"auditadas": auditadas, "fallos": fallos}


def fase_agentes(config: dict) -> dict:
    """
    Detective (dos votos ciegos) + Auditor cruzado para cada empresa
    que lo necesita, con pausas para no reventar las cuotas gratuitas.
    El Auditor ya salta por sí mismo lo que esté auditado — no necesito
    protegerlo desde aquí.
    """
    conn = conectar_db()
    try:
        pendientes = empresas_que_necesitan_analisis(
            conn, config["corte"], config["max_analisis"]
        )
        pendientes, aplazadas = recortar_por_cuota_gemini(
            conn, pendientes, config.get("gemini_limite", 0),
            lambda p: cuota_gemini.llamadas_gemini_de_una_empresa(p[3], config.get("auditor_activo", True)),
        )
    finally:
        conn.close()

    if not pendientes:
        if aplazadas:
            log.warning(
                f"Fase de agentes: {len(aplazadas)} empresas pendientes, pero la cuota gratuita de "
                "Gemini de hoy no da para ninguna — las dejo para la próxima pasada"
            )
            return {"analizadas": 0, "fallos": 0, "aplazadas_por_cuota": len(aplazadas)}
        log.info("Fase de agentes: ninguna empresa necesita análisis nuevo — nada que hacer")
        return {"analizadas": 0, "fallos": 0}

    log.info(
        f"Fase de agentes: {len(pendientes)} empresas pendientes "
        f"(tope por pasada: {config['max_analisis']})"
    )

    # Cuando un modelo agota su CUOTA DIARIA (Gemini free: 20 llamadas/
    # día), reintentar con el siguiente ticker solo produce el mismo 429,
    # así que lo retiro del resto de la pasada -- pero solo tras
    # FALLOS_SEGUIDOS_PARA_RETIRAR fallos consecutivos de ese modelo (un
    # éxito reinicia la cuenta). Retirarlo al primer fallo, asumiendo cuota,
    # sacaba a un modelo entero de la pasada por un 503 suelto o un JSON
    # roto. Si caen los dos, corto la fase entera. Lo que quede pendiente
    # lo recogerá la siguiente pasada — para eso está la condición de
    # disparo por modelo.
    modelos_caidos = set()
    fallos_seguidos = {}
    analizadas, fallos = 0, 0

    for empresa_id, ticker, score, modelos_pendientes in pendientes:
        modelos_a_ejecutar = [m for m in modelos_pendientes if m not in modelos_caidos]
        if not modelos_a_ejecutar:
            log.warning(
                f"{ticker}: sus modelos pendientes ({modelos_pendientes}) están "
                f"retirados de esta pasada — lo dejo para la siguiente"
            )
            continue

        log.info(f"--- Analizando {ticker} (score {score}, faltan: {modelos_a_ejecutar}) ---")

        # Un solo paso: el grafo corre los Detectives pendientes en
        # paralelo y el Auditor cruzado en fan-in (ver grafo_capa3.py).
        # Antes esto eran 2-3 subprocesos con una pausa fija entre cada
        # uno; ahora es un subproceso que hace las tres cosas y yo solo
        # pauso una vez al terminar. La lógica de qué modelo se retira
        # de la pasada por fallos seguidos sigue viviendo aquí.
        exitos = ejecutar_grafo_paso(ticker, modelos_a_ejecutar)
        algun_exito = False

        for modelo in modelos_a_ejecutar:
            if exitos.get(modelo):
                algun_exito = True
                fallos_seguidos[modelo] = 0
            else:
                fallos_seguidos[modelo] = fallos_seguidos.get(modelo, 0) + 1
                if fallos_seguidos[modelo] >= FALLOS_SEGUIDOS_PARA_RETIRAR:
                    modelos_caidos.add(modelo)
                    log.warning(
                        f"Retiro a {modelo} del resto de la pasada: "
                        f"{fallos_seguidos[modelo]} fallos seguidos "
                        "(probable cuota agotada o caída del proveedor)"
                    )
                else:
                    log.warning(
                        f"{modelo} falló en {ticker} "
                        f"({fallos_seguidos[modelo]}/{FALLOS_SEGUIDOS_PARA_RETIRAR} "
                        "seguidos): lo mantengo en la pasada"
                    )

        time.sleep(config["pausa_llm"])

        if algun_exito:
            analizadas += 1
        else:
            fallos += 1

        if len(modelos_caidos) == 2:
            log.warning(
                "Los dos modelos están retirados de esta pasada — corto la "
                "fase de agentes. La siguiente pasada retomará lo pendiente."
            )
            break

    resultado = {"analizadas": analizadas, "fallos": fallos}
    if aplazadas:
        resultado["aplazadas_por_cuota"] = len(aplazadas)
    return resultado


def fase_tesis_v2() -> int:
    """Guardo la instantánea de la tesis V2 (ver docs/tesis-v2.md): con las
    puntuaciones que acaba de dejar la Capa 2, apunto qué empresas marca cada brazo
    (V1 mínimos, V2 máximos, V0 control) y la fecha de hoy. La llamo en cada pasada,
    antes de los agentes, para que el registro no dependa de que yo me acuerde de
    lanzar scorer_v2.py a mano. Si la pasada se repite el mismo día, la instantánea
    se sobrescribe, no se duplica. No es crítica: si falla, lo dejo en el log y la
    pasada sigue. Devuelvo cuántas empresas guardé."""
    try:
        from scorer_v2 import guardar_instantanea, leer_corte, leer_puntuadas
        conn = conectar_db()
        try:
            filas = leer_puntuadas(conn)
            guardadas = guardar_instantanea(conn, filas, leer_corte(conn))
        finally:
            conn.close()
        log.info(f"Tesis V2: instantánea guardada ({guardadas} empresas)")
        return guardadas
    except Exception as e:
        log.warning(f"Tesis V2: no pude guardar la instantánea ({e})")
        return 0


def fase_seguimiento() -> dict:
    """Baja los precios nuevos de las empresas con veredicto y del IWM, para el
    seguimiento de señales (seguimiento_senales.py). No es crítico: si Yahoo
    falla se queda en el log y la pasada sigue."""
    from seguimiento_senales import fase_seguimiento as actualizar
    return actualizar()


def fase_contexto_sector() -> dict:
    """Actualizo el contexto de sector que se enseña en el dashboard (precios de los
    ETFs de sector y titulares del tema, ver contexto_sector.py). Es información para
    quien mira, no entra en el score ni lo leen los agentes. No es crítica: si
    Yahoo o GDELT fallan, queda en el log y la pasada sigue."""
    from contexto_sector import fase_sectores
    return fase_sectores()


def fase_backup() -> bool:
    """Copia de seguridad de la base antes de tocar nada (ver backup_db.py). Si falla,
    la pasada sigue, pero queda anotado para que el aviso de alertas lo cuente."""
    from backup_db import fase_backup as copiar
    ok = copiar()
    if not ok:
        PASOS_FALLIDOS.append("Copia de seguridad")
    return ok


def fase_cambios() -> dict:
    """Guarda la foto de las candidatas de esta pasada (cambios.py), para poder
    enseñar después quién entró, quién salió y a quién le cambió el score. Es
    información para el dashboard: no es crítica."""
    from cambios import fase_cambios as guardar
    return guardar()


def fase_alertas(pasos_fallidos: list = None) -> list:
    """Revisión final de la pasada: errores por modelo, cuota de Gemini, gasto
    y calidad de citas (ver alertas.py). Va al final, cuando ya hay datos de
    esta pasada, y nunca la rompe: si falla, se queda en el log."""
    try:
        from alertas import revisar_y_avisar
        conn = conectar_db()
        try:
            return revisar_y_avisar(conn, pasos_fallidos=pasos_fallidos)
        finally:
            conn.close()
    except Exception as e:
        log.warning(f"Fase de alertas: no pude completarla ({e})")
        return []


def una_pasada(args) -> None:
    inicio = datetime.now()
    anio = inicio.year
    PASOS_FALLIDOS.clear()
    fase_backup()

    conn = conectar_db()
    try:
        config = leer_configuracion_orquestador(conn)
        asegurar_columnas_mda(conn)
    finally:
        conn.close()

    if not args.solo_agentes:
        # La secuencia de la guía de pruebas, automatizada. El orden
        # importa: sin Form 4 nuevos no hay clusters nuevos; sin datos
        # de mercado la Capa 1 no filtra; sin scoring no hay candidatas
        # a las que bajarles los textos.
        pasos = [
            ("Form 4 (trimestre en curso)", ["loader_backfill.py", "--desde", str(anio), "--hasta", str(anio)], False),
        ]
        if args.completo:
            # Antes de trimestres y precios: lo que se rescate aquí entra ya en esta pasada.
            pasos.append(("Bajas y tickers", ["revisar_empresas.py"], False))
            pasos.append(("XBRL (todas las activas)", ["enriquecedor_xbrl.py"], False))
            pasos.append(("Mercado (sin límite)", ["mercado_yfinance.py"], False))
        else:
            # Sin el trimestre nuevo en la base, el 10-Q que lo describe no se puede guardar.
            pasos.append(("XBRL (candidatas)", ["enriquecedor_xbrl.py", "--candidatas"], False))
            pasos.append(("Mercado (lote)", ["mercado_yfinance.py", "--limite", str(LIMITE_MERCADO_PASADA_NORMAL)], False))
        pasos += [
            ("Capa 1 (filtros)", ["filtro_capa1.py"], True),
            ("Capa 2 (scoring)", ["scorer_capa2.py"], True),
            ("MD&A 10-Q", ["ingesta_10q.py"], False),
            ("Eventos 8-K", ["ingesta_8k.py"], False),
            ("13D/G y shelf", ["ingesta_13dg.py"], False),
        ]

        for nombre, argumentos, critico in pasos:
            if not ejecutar_paso(nombre, argumentos, critico):
                # Antes el aborto solo quedaba en el log: con --daemon nadie lo veía y
                # el sistema parecía vivo sin haber analizado nada.
                enviar_telegram(f"⚠️ SmallCap Hunter: la pasada se abortó en «{nombre}» (paso crítico). "
                                f"Mira el log del orquestador.")
                return
        fase_cambios()

    fase_tesis_v2()  # la instantánea va antes de los agentes: refleja el scoring de esta pasada
    resultado = fase_agentes(config)
    auditorias = fase_auditorias(config)
    fase_seguimiento()
    fase_contexto_sector()
    fase_alertas(list(PASOS_FALLIDOS))

    minutos = (datetime.now() - inicio).total_seconds() / 60
    resumen = (
        f"🤖 SmallCap Hunter — pasada completa en {minutos:.0f} min\n"
        f"Empresas analizadas por los agentes: {resultado['analizadas']}"
        + (f" (con fallos: {resultado['fallos']})" if resultado["fallos"] else "")
        + (f"\nAuditorías recuperadas: {auditorias['auditadas']}" if auditorias["auditadas"] else "")
        + (f"\nAplazadas por la cuota de Gemini: {resultado['aplazadas_por_cuota']}" if resultado.get("aplazadas_por_cuota") else "")
    )
    log.info(resumen.replace("🤖 ", ""))
    # El detalle de cada veredicto ya llegó por Telegram desde los
    # propios agentes — esto es solo el cierre de la pasada.
    enviar_telegram(resumen)


def main():
    parser = argparse.ArgumentParser(
        description="Orquestador: pipeline completo + agentes solo donde hay datos nuevos"
    )
    parser.add_argument("--solo-agentes", action="store_true",
                        help="Salta la ingesta y va directo a la fase LLM")
    parser.add_argument("--completo", action="store_true",
                        help="Incluye XBRL completo y mercado sin límite (lento, para cierre de trimestre)")
    parser.add_argument("--daemon", action="store_true",
                        help="Repite la pasada cada scheduler_horas (48 por defecto) hasta Ctrl+C")
    args = parser.parse_args()

    if not args.daemon:
        una_pasada(args)
        return

    while True:
        # Una excepción inesperada en una pasada no puede matar el servicio: se
        # registra, se avisa y se espera a la siguiente. Ctrl+C sí lo para.
        try:
            una_pasada(args)
        except KeyboardInterrupt:
            log.info("Parado por el usuario")
            return
        except Exception as e:
            log.exception("La pasada falló por una excepción inesperada")
            enviar_telegram(f"⚠️ SmallCap Hunter: la pasada falló con una excepción ({type(e).__name__}). "
                            f"El servicio sigue y lo reintentará en la próxima.")

        conn = conectar_db()
        try:
            horas = leer_configuracion_orquestador(conn)["horas"]
        finally:
            conn.close()

        log.info(f"Modo daemon: próxima pasada en {horas}h (Ctrl+C para parar)")
        try:
            time.sleep(horas * 3600)
        except KeyboardInterrupt:
            log.info("Parado por el usuario")
            return


if __name__ == "__main__":
    main()
