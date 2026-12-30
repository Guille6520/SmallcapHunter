"""
revisar_empresas.py — corrige tickers y nombres que cambian y rescata las bajas por error

Contrasta la tabla empresas con la lista oficial de la SEC de quién cotiza hoy:

  1. Tickers: el cargador de Form 4 guarda el ticker la primera vez que ve la
     empresa y no lo vuelve a tocar. Si luego cambia de nombre, Yahoo no da
     precio (o da el de otra empresa) y la Capa 1 deja de evaluarla.
  2. Bajas: una empresa dada de baja no se volvía a mirar nunca. Si cotiza y la
     SEC tiene un trimestre reciente, la reactivo y guardo sus trimestres.
  3. Nombres: con el nombre pasa lo mismo que con el ticker, y los modelos lo
     leen al analizar la empresa.

En diciembre de 2026 había 470 empresas dadas de baja por error y 262 activas con
el ticker antiguo (docs/registro-experimentos.md).

Cómo usarlo:
  python revisar_empresas.py                 # todo (unos 20 min)
  python revisar_empresas.py --solo-tickers  # solo tickers y nombres (segundos)
"""

import argparse
import logging
import re
import time

import requests

from enriquecedor_xbrl import (
    MAX_FRACCION_ERRORES,
    PAUSA_ENTRE_REQUESTS,
    SEC_HEADERS,
    asegurar_clave_cierre,
    conectar_db,
    construir_trimestres,
    descargar_companyfacts,
    guardar_trimestres,
    tiene_trimestre_reciente,
)
from ingesta_10q import asegurar_columnas

log = logging.getLogger(__name__)

URL_LISTA_SEC = "https://www.sec.gov/files/company_tickers_exchange.json"
BOLSAS = {"Nasdaq", "NYSE", "CBOE"}

# La lista trae unas 10.000 filas. Si llega mucho más corta es una respuesta
# rota, y no quiero cambiar tickers a partir de ella.
MINIMO_FILAS_LISTA = 5000


def agrupar_lista(filas: list) -> dict:
    """De las filas [cik, nombre, ticker, bolsa] a {cik: [tickers]}, solo las que cotizan en bolsa."""
    por_cik = {}
    for cik, _nombre, ticker, bolsa in filas:
        if bolsa in BOLSAS and ticker:
            por_cik.setdefault(str(cik).zfill(10), []).append(ticker)
    return por_cik


def nombres_lista(filas: list) -> dict:
    """{cik: nombre} de las que cotizan en bolsa."""
    return {str(cik).zfill(10): nombre for cik, nombre, ticker, bolsa in filas if bolsa in BOLSAS and ticker and nombre}


def descargar_lista_sec() -> list:
    r = requests.get(URL_LISTA_SEC, headers=SEC_HEADERS, timeout=30)
    r.raise_for_status()
    filas = r.json()["data"]
    if len(filas) < MINIMO_FILAS_LISTA:
        raise RuntimeError(f"La lista de la SEC trae solo {len(filas)} filas: no la uso")
    return filas


def elegir_ticker(tickers: list):
    """
    El de la acción ordinaria. El guion marca otra clase: BF-B es una acción de
    clase B y me vale; PCG-PA es una preferente, y su precio no es el de la empresa.
    """
    ordinarios = [t for t in tickers if "-" not in t] or [t for t in tickers if re.search(r"-[A-C]$", t)]
    return ordinarios[0] if ordinarios else None


def ticker_nuevo(actual: str, tickers: list):
    """El ticker que debería tener la empresa, o None si el que tiene sigue siendo válido."""
    actual = (actual or "").strip()
    if actual in tickers or actual.replace(".", "-") in tickers:
        return None
    return elegir_ticker(tickers)


def actualizar_tickers(conn, lista: dict) -> int:
    """Pone al día el ticker de las empresas activas que cotizan en bolsa."""
    cur = conn.cursor()
    try:
        cur.execute("select id, cik, ticker from empresas where activa = true")
        cambios = [
            (nuevo, empresa_id, actual)
            for empresa_id, cik, actual in cur.fetchall()
            if (nuevo := ticker_nuevo(actual, lista.get(cik, [])))
        ]
        for nuevo, empresa_id, actual in cambios:
            # ultimo_update a null para que el paso de mercado pida ya el precio nuevo
            cur.execute("update empresas set ticker = %s, ultimo_update = null where id = %s", (nuevo, empresa_id))
            log.info(f"Ticker {actual or '(vacío)'} -> {nuevo} (empresa {empresa_id})")
        conn.commit()
        return len(cambios)
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def mismo_nombre(a: str, b: str) -> bool:
    """Ignora mayúsculas y puntuación: «Eos Energy, Inc.» y «EOS ENERGY INC» son el mismo."""
    return re.sub(r"[\W_]+", "", (a or "").upper()) == re.sub(r"[\W_]+", "", (b or "").upper())


def actualizar_nombres(conn, nombres: dict) -> int:
    """Pone al día el nombre de las empresas activas que cotizan en bolsa."""
    cur = conn.cursor()
    try:
        cur.execute("select id, cik, nombre from empresas where activa = true")
        cambios = [
            (nombres[cik], empresa_id, actual)
            for empresa_id, cik, actual in cur.fetchall()
            if cik in nombres and not mismo_nombre(actual, nombres[cik])
        ]
        for nuevo, empresa_id, actual in cambios:
            cur.execute("update empresas set nombre = %s where id = %s", (nuevo, empresa_id))
            log.info(f"Nombre {actual or '(vacío)'} -> {nuevo} (empresa {empresa_id})")
        conn.commit()
        return len(cambios)
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def reactivar(conn, empresa_id: int, ticker) -> None:
    cur = conn.cursor()
    try:
        cur.execute(
            """
            update empresas set
                activa = true, estado = 'descubierta', fecha_baja = null, motivo_baja = null,
                ticker = coalesce(%s, ticker), ultimo_update = null
            where id = %s and activa = false
            """,
            (ticker, empresa_id),
        )
        conn.commit()
    finally:
        cur.close()


def revisar_bajas(conn, lista: dict, ventana: int = 12) -> dict:
    """Reactiva las empresas de baja que cotizan en bolsa y tienen un trimestre reciente en la SEC."""
    cur = conn.cursor()
    try:
        cur.execute("select id, cik, ticker from empresas where activa = false order by id")
        bajas = [b for b in cur.fetchall() if b[1] in lista]
    finally:
        cur.close()

    cuenta = {"revisadas": len(bajas), "reactivadas": 0, "errores": 0}
    for i, (empresa_id, cik, ticker) in enumerate(bajas, 1):
        try:
            facts = descargar_companyfacts(cik)
            trimestres = construir_trimestres(facts, ventana) if facts else []
            if tiene_trimestre_reciente(trimestres):
                # Primero los trimestres: si fallan, la empresa sigue de baja y se reintenta
                guardar_trimestres(conn, empresa_id, trimestres)
                reactivar(conn, empresa_id, ticker_nuevo(ticker, lista[cik]))
                cuenta["reactivadas"] += 1
                log.info(f"Reactivada {ticker} (empresa {empresa_id})")
        except Exception as e:
            log.error(f"Error revisando {ticker} (CIK {cik}): {e}")
            cuenta["errores"] += 1
            if conn.closed:
                log.error(f"Se perdió la conexión con la base en {i} de {len(bajas)}: paro")
                break
            conn.rollback()
        if i % 200 == 0:
            log.info(f"Progreso: {i}/{len(bajas)} | {cuenta}")
        time.sleep(PAUSA_ENTRE_REQUESTS)
    return cuenta


def main():
    parser = argparse.ArgumentParser(description="Corrige tickers y nombres antiguos y rescata bajas por error")
    parser.add_argument("--solo-tickers", action="store_true", help="No revisa las empresas de baja")
    args = parser.parse_args()

    filas = descargar_lista_sec()
    lista = agrupar_lista(filas)
    conn = conectar_db()
    try:
        cambiados = actualizar_tickers(conn, lista)
        log.info(f"Tickers actualizados: {cambiados}")
        if args.solo_tickers:
            log.info(f"Nombres actualizados: {actualizar_nombres(conn, nombres_lista(filas))}")
            return
        asegurar_columnas(conn)
        asegurar_clave_cierre(conn)
        cuenta = revisar_bajas(conn, lista)
        log.info(f"Bajas: {cuenta}")
        if not conn.closed:
            # Al final, para que las recién reactivadas también salgan con su nombre de hoy
            log.info(f"Nombres actualizados: {actualizar_nombres(conn, nombres_lista(filas))}")
        if conn.closed or cuenta["errores"] > cuenta["revisadas"] * MAX_FRACCION_ERRORES:
            raise SystemExit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
