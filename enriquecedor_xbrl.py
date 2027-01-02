"""
enriquecedor_xbrl.py — descarga métricas financieras trimestrales de la SEC

Para cada empresa que ya tengo en la tabla empresas, llama a la API
de companyfacts de la SEC y extrae los datos XBRL de los últimos N trimestres.

La SEC tiene una API JSON gratuita que devuelve todos los datos históricos
de una empresa en una sola llamada.

A veces la SEC tarda semanas en añadir a ese JSON un 10-Q ya presentado. Para
las candidatas, si falta el último, leo sus cifras del XML del propio informe
(completar_con_ultimo_10q).

URL del endpoint:
  https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json

Cómo usarlo:
  # Enriquece todas las empresas activas (modo producción):
  python enriquecedor_xbrl.py

  # Solo un CIK concreto (para depurar o testear):
  python enriquecedor_xbrl.py --cik 0000320193

  # Limita cuántas empresas procesa (útil para probar sin esperar horas):
  python enriquecedor_xbrl.py --limite 50

  # Reprocesa las empresas que YA tienen trimestres guardados — lo uso
  # después de un fix en el extractor (como el fallback de gross_profit)
  # para aplicar la lógica nueva sin rehacer el backfill desde cero.
  # on conflict do update hace que sea seguro ejecutarlo las veces que
  # haga falta. (Antes esto era un script aparte, reprocesar_xbrl.py.)
  python enriquecedor_xbrl.py --reprocesar
"""

import os
import time
import logging
import argparse
import xml.etree.ElementTree as ET
from datetime import datetime, date, timedelta
from typing import Optional

import requests
import psycopg2
from psycopg2.extras import execute_values

from ingesta_10q import TOLERANCIA_CIERRE_DIAS, asegurar_columnas, obtener_ultimo_10q
from normalizar import normalizar_cik
from dotenv import load_dotenv

# Cargo el .env de la carpeta si existe — así las claves no dependen de
# pegarlas a mano en cada sesión nueva de PowerShell.
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger(__name__)

# La SEC obligó a las "smaller reporting companies" (las small caps que
# analiza este sistema) a presentar XBRL a partir del primer 10-Q con
# periodo fiscal cerrado el 15 de junio de 2011 o después. Los trimestres
# justo posteriores al mandato (2011-2012) además tienen peor calidad —
# un estudio académico encontró un declive medible en la comparabilidad
# de los datos durante esa fase de transición, porque las empresas estaban
# aprendiendo a etiquetar. Por eso pongo el corte un año después de la
# fecha legal, no justo en el límite.
FECHA_CORTE_XBRL_FIABLE = date(2012, 6, 15)

DB_CONFIG = {
    "host":     os.getenv("DB_HOST", "127.0.0.1"),
    "port":     os.getenv("DB_PORT", "5434"),
    "dbname":   os.getenv("DB_NAME", "smallcap_hunter"),
    "user":     os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

# La SEC exige un User-Agent con contacto REAL — email falso = riesgo de 403.
SEC_HEADERS = {
    "User-Agent": f"SmallCapHunter {os.getenv('SEC_CONTACT_EMAIL', 'configura-SEC_CONTACT_EMAIL@en-tu-.env')}",
    "Accept-Encoding": "gzip, deflate",
}

# La SEC exige máximo 10 req/seg. Me quedo en 8 para tener margen.
# Con miles de empresas el backfill tarda horas — es lo esperado.
PAUSA_ENTRE_REQUESTS = 0.13

# Por encima de esta parte de empresas con error, la ejecución cuenta como fallida.
MAX_FRACCION_ERRORES = 0.2


# Dos cifras del mismo periodo que difieren más que esto (0,5 %) no son un
# redondeo: la empresa ha rehecho sus cuentas.
TOLERANCIA_RESTA = 0.005


# Mapa de etiquetas XBRL a los campos de mi tabla.
# La API de la SEC devuelve los datos bajo el namespace us-gaap.
# Cada etiqueta puede tener múltiples variantes históricas — las fusiono
# todas en una sola serie (ver extraer_serie_xbrl), con las primeras de
# cada lista ganando cuando hay conflicto de fechas.
XBRL_CAMPOS = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ],
    "gross_profit": [
        "GrossProfit",
    ],
    # No es un campo de mi tabla — lo uso solo para derivar gross_profit
    # cuando la empresa no reporta GrossProfit directamente. Muchos
    # retailers y marketplaces (Amazon, Walmart) no usan la etiqueta
    # GrossProfit; reportan el coste de ventas y hay que restar.
    "cost_of_revenue": [
        "CostOfRevenue",
        "CostOfGoodsAndServicesSold",
        "CostOfGoodsSold",
        "CostOfServices",
    ],
    "net_income": [
        "NetIncomeLoss",
        "NetIncomeLossAvailableToCommonStockholdersBasic",
        "ProfitLoss",
    ],
    "operating_cash_flow": [
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ],
    "accounts_receivable": [
        "AccountsReceivableNetCurrent",
        "ReceivablesNetCurrent",
    ],
    "shares_outstanding": [
        "CommonStockSharesOutstanding",
        "EntityCommonStockSharesOutstanding",
    ],
}


def conectar_db():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.autocommit = False
    return conn


def descargar_companyfacts(cik: str) -> Optional[dict]:
    """
    Descarga el JSON de companyfacts de la SEC para un CIK dado.
    Este endpoint devuelve TODOS los datos XBRL históricos de la empresa
    en una sola llamada — es la forma más eficiente de acceder a los datos.

    Reintento hasta 3 veces con backoff exponencial si hay errores de red.

    None significa SOLO que la SEC no tiene XBRL de esta empresa (404): quien
    me llama la da de baja. Si lo que falla es la red o la respuesta, lanzo
    una excepción, para que un corte no dé de baja a empresas vivas.
    """
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

    for intento in range(3):
        try:
            r = requests.get(url, headers=SEC_HEADERS, timeout=20)

            if r.status_code == 404:
                # La empresa existe en mi BD pero no tiene datos XBRL.
                # Pasa con empresas muy pequeñas o que dejaron de cotizar
                # antes de que la SEC implantara XBRL (anterior a 2009).
                return None

            if r.status_code == 429:
                espera = 60 * (intento + 1)
                log.warning(f"Rate limit SEC — espero {espera}s")
                time.sleep(espera)
                continue

            r.raise_for_status()
            return r.json()

        except requests.exceptions.Timeout:
            log.warning(f"Timeout para CIK {cik} — intento {intento+1}/3")
            time.sleep(5 * (intento + 1))
        except Exception as e:
            log.error(f"Error descargando CIK {cik}: {e}")
            time.sleep(3)

    raise RuntimeError(f"companyfacts de CIK {cik} no disponible tras 3 intentos")


def leer_informe_xbrl(contenido: bytes, informe: dict) -> list:
    """
    Las cifras de un 10-Q sacadas de su propio XML, con la misma forma que en
    companyfacts: [(espacio, etiqueta, unidad, dato), ...]. Así el resto del
    módulo no distingue de dónde vienen.

    Solo cojo los totales de la empresa. Los contextos con segmento (por país,
    por producto...) los dejo fuera, igual que hace companyfacts.
    """
    xbrli = "{http://www.xbrl.org/2003/instance}"
    raiz = ET.fromstring(contenido)

    contextos = {}
    for c in raiz.iter(f"{xbrli}context"):
        if c.find(f"{xbrli}entity/{xbrli}segment") is not None or c.find(f"{xbrli}scenario") is not None:
            continue
        periodo = {hijo.tag.replace(xbrli, ""): (hijo.text or "").strip() for hijo in c.find(f"{xbrli}period")}
        if "instant" in periodo:
            contextos[c.get("id")] = {"end": periodo["instant"]}
        elif "endDate" in periodo:
            contextos[c.get("id")] = {"start": periodo["startDate"], "end": periodo["endDate"]}

    # Las unidades compuestas (dólares por acción) no tienen 'measure' directo y no las uso.
    unidades = {}
    for u in raiz.iter(f"{xbrli}unit"):
        medida = u.find(f"{xbrli}measure")
        if medida is not None:
            unidades[u.get("id")] = medida.text.strip().split(":")[-1]

    portada, cifras = {}, []
    for nodo in raiz:
        espacio, _, etiqueta = nodo.tag[1:].partition("}")
        espacio = next((e for e in ("us-gaap", "dei") if f"/{e}/" in espacio), None)
        if not espacio or not nodo.text:
            continue
        if espacio == "dei":
            portada.setdefault(etiqueta, nodo.text.strip())
        if nodo.get("contextRef") in contextos and nodo.get("unitRef") in unidades:
            cifras.append((espacio, etiqueta, unidades[nodo.get("unitRef")],
                           {**contextos[nodo.get("contextRef")], "val": float(nodo.text)}))

    anio = portada.get("DocumentFiscalYearFocus")
    comun = {
        "accn": informe["accession"], "filed": informe["fecha_filing"], "form": "10-Q",
        "fy": int(anio) if anio else None, "fp": portada.get("DocumentFiscalPeriodFocus"),
    }
    return [(espacio, etiqueta, unidad, {**dato, **comun}) for espacio, etiqueta, unidad, dato in cifras]


def completar_con_ultimo_10q(facts: dict, cik: str) -> bool:
    """
    Si el último 10-Q presentado no está en companyfacts, añado a facts las
    cifras del propio informe. Devuelvo True si he añadido algo.

    VIRC presentó el suyo el 7-dic-2026 y tres semanas después companyfacts
    seguía sin él: sin ese trimestre no hay dónde guardar el texto, y sin texto
    no hay análisis. Cuando la SEC lo añade, sus datos pisan estos (la fila es
    la misma: empresa y fecha de cierre).

    Si algo falla, aviso y sigo con lo que hay: es un extra, y perder por él
    los trimestres que sí tengo sería peor.
    """
    informe = obtener_ultimo_10q(cik)
    if not informe or not informe["documento"]:
        return False
    publicados = {
        dato.get("accn")
        for etiquetas in facts.get("facts", {}).values()
        for etiqueta in etiquetas.values()
        for datos in etiqueta.get("units", {}).values()
        for dato in datos
    }
    if informe["accession"] in publicados:
        return False

    url = (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{informe['accession'].replace('-', '')}/"
           f"{informe['documento'].rsplit('.', 1)[0]}_htm.xml")
    try:
        time.sleep(PAUSA_ENTRE_REQUESTS)
        r = requests.get(url, headers=SEC_HEADERS, timeout=30)
        r.raise_for_status()
        cifras = leer_informe_xbrl(r.content, informe)
    except Exception as e:
        log.warning(f"CIK {cik}: el 10-Q de {informe['fecha_cierre']} no está en companyfacts "
                    f"y no pude leerlo del informe: {e}")
        return False

    for espacio, etiqueta, unidad, dato in cifras:
        (facts.setdefault("facts", {}).setdefault(espacio, {}).setdefault(etiqueta, {})
         .setdefault("units", {}).setdefault(unidad, []).append(dato))
    log.info(f"CIK {cik}: el 10-Q de {informe['fecha_cierre']} aún no está en companyfacts; "
             f"leo {len(cifras)} cifras del propio informe")
    return bool(cifras)


def descargar_sic(cik: str) -> Optional[dict]:
    """
    Descarga el SIC (código de sector) y algunos metadatos básicos
    desde el endpoint de submissions de la SEC. Es una llamada aparte
    de companyfacts porque la SEC los separa en dos endpoints distintos.

    Uso esto para poder tratar cada sector con sus métricas propias:
    un banco no tiene "gross profit" en el sentido tradicional, un REIT
    tampoco — sin el SIC no puedo distinguir "dato ausente por error"
    de "dato que no aplica a este tipo de negocio".
    """
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"

    for intento in range(3):
        try:
            r = requests.get(url, headers=SEC_HEADERS, timeout=20)

            if r.status_code == 404:
                return None

            if r.status_code == 429:
                espera = 60 * (intento + 1)
                log.warning(f"Rate limit SEC (submissions) — espero {espera}s")
                time.sleep(espera)
                continue

            r.raise_for_status()
            data = r.json()
            return {
                "sic":             data.get("sic"),
                "sic_description": data.get("sicDescription"),
                "nombre":          data.get("name"),
            }

        except requests.exceptions.Timeout:
            log.warning(f"Timeout SIC para CIK {cik} — intento {intento+1}/3")
            time.sleep(5 * (intento + 1))
        except requests.exceptions.JSONDecodeError:
            return None
        except Exception as e:
            log.error(f"Error descargando SIC de CIK {cik}: {e}")
            if intento == 2:
                return None
            time.sleep(3)

    return None


def _duracion_dias(entrada: dict) -> Optional[int]:
    """
    Calcula la duración en días de un periodo XBRL usando start y end.
    Lo necesito para distinguir datos trimestrales (~90 días) de los
    acumulados (180, 270) y anuales (365).

    Los valores de balance (shares, accounts receivable) no tienen start
    porque son una foto puntual, no un periodo. En ese caso devuelvo None
    y los trato aparte.
    """
    inicio = entrada.get("start")
    fin = entrada.get("end")
    if not inicio or not fin:
        return None
    try:
        d_inicio = datetime.strptime(inicio, "%Y-%m-%d").date()
        d_fin = datetime.strptime(fin, "%Y-%m-%d").date()
        return (d_fin - d_inicio).days
    except (ValueError, TypeError):
        return None


def _es_trimestral(entrada: dict) -> bool:
    """
    Un periodo es trimestral si dura entre 80 y 100 días.
    Uso un rango en lugar de exactamente 90 porque los trimestres reales
    varían: febrero acorta, algunos cierres caen en fin de semana, etc.
    """
    dias = _duracion_dias(entrada)
    return dias is not None and 80 <= dias <= 100


def extraer_serie_xbrl(facts: dict, etiquetas: list, es_flujo: bool) -> dict:
    """
    Dentro del JSON de companyfacts, los datos están en:
      facts -> us-gaap -> {etiqueta} -> units -> USD -> [{...}]

    Cada elemento tiene: start, end, val, form, fp, fy, frame (opcional).

    Aquí está la parte delicada. Hay dos tipos de métrica:

    - Métricas de FLUJO (revenue, net income, cash flow): la SEC las reporta
      de forma ACUMULADA dentro del año fiscal. El Q2 trae 6 meses, no 3.
      Solo me quedo con los periodos de ~90 días para tener el trimestre real.

    - Métricas de STOCK (shares outstanding, accounts receivable): son una
      foto puntual en la fecha de cierre, no un periodo. No las filtro por
      duración porque no tienen 'start'.

    FUSIÓN DE ETIQUETAS. La primera versión devolvía la primera etiqueta
    que tuviera datos y descartaba las demás. Eso truncaba series enteras:
    muchas empresas cambiaron de SalesRevenueNet a
    RevenueFromContractWithCustomer... en 2018 (la transición a ASC 606),
    y quedarme con una sola etiqueta significaba perder la mitad de la
    serie justo donde el análisis de aceleración necesita continuidad.
    Ahora recorro TODAS las etiquetas en orden de prioridad y fusiono:
    la primera etiqueta que aporta una fecha "gana" esa fecha, y las
    siguientes solo rellenan los huecos que queden.

    Aquí solo salen los trimestres que la empresa publica sueltos. El cuarto
    casi nunca lo está, y la caja solo lo está en el primero: esos los calculo
    aparte (ver trimestres_por_resta).

    Cuando hay reexpresiones (la SEC republica el mismo periodo tras una
    enmienda), me quedo con la que tiene el 'fy'/'fp' más reciente, que es
    la versión corregida más fiable.
    """
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    orden_fp = {"Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4, "FY": 5}

    serie = {}

    for etiqueta in etiquetas:
        if etiqueta not in us_gaap:
            continue

        units = us_gaap[etiqueta].get("units", {})
        datos = units.get("USD") or units.get("shares") or []
        if not datos:
            continue

        # Solo filings periódicos reales
        datos = [d for d in datos if d.get("form") in ("10-Q", "10-K")]

        if es_flujo:
            # Para métricas de flujo, quedarme solo con los trimestres reales
            # (~90 días) resuelve el problema del acumulado de golpe.
            datos = [d for d in datos if _es_trimestral(d)]
        # Para métricas de stock no filtro por duración: no tienen periodo.

        if not datos:
            continue

        # Dentro de esta etiqueta, deduplico por fecha de fin quedándome
        # con la reexpresión más reciente: ordeno por (fy, fp) ascendente
        # y la última gana.
        parcial = {}
        for d in sorted(
            datos,
            key=lambda x: (x.get("fy") or 0, orden_fp.get(x.get("fp"), 0))
        ):
            parcial[d["end"]] = d

        # Fusiono con lo acumulado: las etiquetas anteriores (más
        # prioritarias) conservan sus fechas; esta solo rellena huecos.
        for fecha_fin, d in parcial.items():
            if fecha_fin not in serie:
                serie[fecha_fin] = d

    return serie


def _distintos(a: float, b: float) -> bool:
    return abs(a - b) > TOLERANCIA_RESTA * max(abs(a), abs(b), 1)


def _es_dudosa(largo: list, corto: list, cifras: dict, sueltos: list) -> bool:
    """
    ¿Mezcla esta resta cuentas hechas con criterios distintos? Pasa cuando la
    empresa rehace sus cifras, por ejemplo al vender un negocio: el 10-K da el
    año sin él y el acumulado de nueve meses todavía lo incluye.

    largo y corto son los datos presentados de cada acumulado, por orden de
    presentación; cifras, todos los de esa etiqueta por periodo; sueltos, los
    trimestres publicados que caben en el corto.
    """
    cambia_largo = any(_distintos(d["val"], largo[-1]["val"]) for d in largo)
    cambia_corto = any(_distintos(d["val"], corto[-1]["val"]) for d in corto)
    presentado = largo[0]["filed"]
    corto_posterior = corto[-1]["filed"] > presentado

    # Si se han rehecho los dos, los últimos valores vuelven a ser comparables.
    if (cambia_largo or cambia_corto) and not (cambia_largo and cambia_corto and corto_posterior):
        return True

    # ¿El informe que trae el acumulado largo corrige cifras de años anteriores?
    # Entonces ese acumulado también va con el criterio nuevo, y el corto no.
    if not (cambia_largo or cambia_corto or corto_posterior):
        for datos in cifras.values():
            antes = [d["val"] for d in datos if d["filed"] < presentado]
            ahora = [d["val"] for d in datos if d["filed"] == presentado]
            if antes and ahora and _distintos(antes[-1], ahora[-1]):
                return True

    # Los trimestres publicados tienen que sumar el acumulado del que resto.
    completos = len(sueltos) == round(_duracion_dias(corto[-1]) / 91)
    return completos and _distintos(sum(sueltos), corto[-1]["val"])


def trimestres_por_resta(facts: dict, etiquetas: list, solo_cuarto: bool) -> dict:
    """
    Los trimestres que la empresa no publica sueltos, restando acumulados del
    mismo año: el cuarto es el año del 10-K menos los nueve meses del 10-Q de
    septiembre. Con la caja pasa en todos menos en el primero, porque los 10-Q
    solo dan lo que va de año (solo_cuarto=False los calcula todos).

    Devuelvo {fecha_fin: dato}, con la forma que tienen en companyfacts. Un
    None es una resta que no me creo (ver _es_dudosa): prefiero el hueco a una
    cifra inventada. Tampoco pruebo entonces con otra etiqueta, porque la duda
    es sobre las cuentas de la empresa, no sobre el nombre del dato.
    """
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    minimo = 340 if solo_cuarto else 170
    resultado = {}

    for etiqueta in etiquetas:
        cifras = {}
        for d in us_gaap.get(etiqueta, {}).get("units", {}).get("USD", []):
            if d.get("form") in ("10-Q", "10-K") and d.get("filed") and _duracion_dias(d):
                cifras.setdefault((d["start"], d["end"]), []).append(d)
        for datos in cifras.values():
            datos.sort(key=lambda d: d["filed"])

        for (inicio, fin), largo in cifras.items():
            dias = _duracion_dias(largo[0])
            if fin in resultado or not minimo <= dias <= 380:
                continue
            corto = next((datos for (i, _), datos in cifras.items()
                          if i == inicio and _duracion_dias(datos[0]) >= 80
                          and 80 <= dias - _duracion_dias(datos[0]) <= 100), None)
            if not corto:
                continue

            fin_corto = corto[0]["end"]
            sueltos = [datos[-1]["val"] for (i, f), datos in cifras.items()
                       if _es_trimestral(datos[0]) and inicio <= i and f <= fin_corto]
            if _es_dudosa(largo, corto, cifras, sueltos):
                resultado[fin] = None
                continue
            empieza = date.fromisoformat(fin_corto) + timedelta(days=1)
            resultado[fin] = {**largo[0], "start": empieza.isoformat(),
                              "val": largo[-1]["val"] - corto[-1]["val"]}
    return resultado


def fecha_a_trimestre(fecha_str: str) -> tuple:
    """
    Convierte una fecha de fin de trimestre al año y trimestre fiscal.
    La SEC usa la fecha de fin del periodo — ej: 2023-03-31 es Q1 para Apple
    pero podría ser Q2 para una empresa con año fiscal diferente.

    Uso el mes de fin de periodo para inferir el trimestre:
      Mes 3  (marzo)     -> Q1 de muchas empresas con año fiscal enero-diciembre
      Mes 6  (junio)     -> Q2
      Mes 9  (septiembre)-> Q3
      Mes 12 (diciembre) -> Q4

    Esto es una aproximación — el año fiscal real está en el campo 'fy'
    del JSON de la SEC, que uso cuando está disponible.
    """
    try:
        d = datetime.strptime(fecha_str, "%Y-%m-%d").date()
        mes = d.month

        # Mapeo mes de cierre a trimestre fiscal aproximado
        if mes in (1, 2, 3):
            return d.year, 1
        elif mes in (4, 5, 6):
            return d.year, 2
        elif mes in (7, 8, 9):
            return d.year, 3
        else:
            return d.year, 4

    except (ValueError, TypeError):
        return None, None


def etiquetas_fiscales(facts: dict, etiquetas: list) -> dict:
    """
    El año y trimestre fiscal de cada cierre: {fecha_fin: (anio, trimestre)}.

    En companyfacts, 'fy' y 'fp' no describen el dato sino el INFORME que lo
    publica. Septiembre de 2025 sale en su 10-Q (fy 2025) y otra vez, como
    comparativa, en el de 2026 (fy 2026). Por eso uso el primer informe que lo
    publicó, mirando todas las etiquetas a la vez: una empresa que cambia de
    etiqueta republica los trimestres viejos bajo la nueva.

    Si ni el primero es el suyo (salió a bolsa después), llega un año tarde o
    más: le resto esos años.

    El cierre del año es el del cuarto trimestre, aunque nadie lo publique
    suelto: lo saco de los datos anuales del 10-K.
    """
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    primeros = {}
    for etiqueta in etiquetas:
        for d in us_gaap.get(etiqueta, {}).get("units", {}).get("USD", []):
            anual = (_duracion_dias(d) or 0) >= 340
            if d.get("form") not in ("10-Q", "10-K") or not (anual or _es_trimestral(d)):
                continue
            previo = primeros.get((anual, d["end"]))
            if previo is None or (d.get("filed") or "9999") < (previo.get("filed") or "9999"):
                primeros[(anual, d["end"])] = d

    resultado = {}
    # Primero los trimestrales: si un cierre tiene etiqueta propia, manda esa.
    for (anual, fin), d in sorted(primeros.items(), key=lambda x: x[0]):
        if fin in resultado:
            continue
        trimestre = ({"FY": 4} if anual else {"Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4}).get(d.get("fp"))
        if not d.get("fy") or not trimestre:
            continue
        retraso = 0
        if d.get("filed"):
            retraso = round((date.fromisoformat(d["filed"]) - date.fromisoformat(fin)).days / 365)
        resultado[fin] = (d["fy"] - retraso, trimestre)
    return resultado


def _hay_cierre_cerca(serie: dict, fin: str) -> bool:
    return any(abs((date.fromisoformat(f) - date.fromisoformat(fin)).days) <= TOLERANCIA_CIERRE_DIAS for f in serie)


def _sin_cierres_repetidos(serie: dict) -> list:
    """
    Las fechas de cierre, de la más reciente a la más antigua. Si dos distan
    unos días son el mismo trimestre fechado de dos maneras (30 de septiembre
    y 1 de octubre): me quedo con la del informe más nuevo.
    """
    fechas = []
    for fin in sorted(serie, reverse=True):
        cerca = fechas and (date.fromisoformat(fechas[-1]) - date.fromisoformat(fin)).days <= TOLERANCIA_CIERRE_DIAS
        if not cerca:
            fechas.append(fin)
        elif (serie[fin].get("filed") or "") > (serie[fechas[-1]].get("filed") or ""):
            fechas[-1] = fin
    return fechas


def construir_trimestres(facts: dict, ventana: int) -> list:
    """
    Construye una lista de dicts con las métricas por trimestre.
    Solo devuelvo los últimos N trimestres (ventana).

    La lógica:
    1. Extraigo la serie de cada métrica XBRL (etiquetas ya fusionadas) y le
       añado los trimestres que se pueden calcular restando acumulados
    2. Las fechas de fin de trimestre del revenue son la referencia
    3. Para cada fecha, construyo una fila con todos los valores
    """
    # Marco qué campos son de flujo (acumulados en el año) y cuáles de stock
    # (foto puntual). El tratamiento en extraer_serie_xbrl es distinto.
    campos_flujo = {"revenue", "gross_profit", "net_income",
                    "operating_cash_flow", "cost_of_revenue"}

    series = {}
    for campo, etiquetas in XBRL_CAMPOS.items():
        series[campo] = extraer_serie_xbrl(
            facts, etiquetas, es_flujo=(campo in campos_flujo)
        )
        if campo in campos_flujo:
            calculados = trimestres_por_resta(facts, etiquetas, solo_cuarto=(campo != "operating_cash_flow"))
            for fin, dato in calculados.items():
                # Unas ventas negativas no existen: son dos acumulados que no casan.
                if dato and (campo != "revenue" or dato["val"] > 0) and not _hay_cierre_cerca(series[campo], fin):
                    series[campo][fin] = dato

    # Las fechas de fin de periodo del revenue son la referencia.
    # Si no hay revenue trimestral, la empresa no me sirve para el análisis.
    if not series.get("revenue"):
        return []

    fechas = _sin_cierres_repetidos(series["revenue"])[:ventana]
    fiscales = etiquetas_fiscales(facts, XBRL_CAMPOS["revenue"])

    trimestres = []
    for fecha_fin in fechas:
        entrada_rev = series["revenue"].get(fecha_fin, {})

        # Son una etiqueta para leer, no la identidad de la fila (esa es
        # fecha_fin). Caigo en la inferencia por mes si la SEC no los da.
        anio, trimestre = fiscales.get(fecha_fin) or fecha_a_trimestre(fecha_fin)
        if not anio or not trimestre:
            continue

        try:
            fecha_fin_dt = datetime.strptime(fecha_fin, "%Y-%m-%d").date()
            fecha_inicio_str = entrada_rev.get("start")
            if fecha_inicio_str:
                fecha_inicio = datetime.strptime(fecha_inicio_str, "%Y-%m-%d").date()
            else:
                fecha_inicio = fecha_fin_dt - timedelta(days=90)
        except (ValueError, TypeError):
            fecha_inicio = None
            fecha_fin_dt = None

        revenue_val = _valor(series["revenue"], fecha_fin)
        gross_profit_val = _valor(series["gross_profit"], fecha_fin)

        # Si la empresa no reporta GrossProfit directamente, lo derivo
        # restando el coste de ventas al revenue — es lo que haría
        # cualquier analista a mano. Solo lo calculo si tengo ambos
        # datos del MISMO trimestre; si falta cualquiera, dejo el gross
        # profit en None en vez de inventar un número a medias.
        if gross_profit_val is None:
            costo_val = _valor(series["cost_of_revenue"], fecha_fin)
            if revenue_val is not None and costo_val is not None:
                gross_profit_val = revenue_val - costo_val

        fila = {
            "anio_fiscal":          anio,
            "trimestre":            trimestre,
            "fecha_inicio":         fecha_inicio,
            "fecha_fin":            fecha_fin_dt,
            "revenue":              revenue_val,
            "gross_profit":         gross_profit_val,
            "net_income":           _valor(series["net_income"], fecha_fin),
            "operating_cash_flow":  _valor(series["operating_cash_flow"], fecha_fin),
            "accounts_receivable":  _valor(series["accounts_receivable"], fecha_fin),
            "shares_outstanding":   _valor(series["shares_outstanding"], fecha_fin),
        }

        # Descarto trimestres anteriores al corte de fiabilidad XBRL.
        # No es un límite arbitrario: antes de esa fecha las small caps
        # no estaban obligadas a presentar XBRL, o llevaban muy poco
        # tiempo haciéndolo y los datos son más propensos a errores.
        if fecha_fin_dt and fecha_fin_dt < FECHA_CORTE_XBRL_FIABLE:
            continue

        trimestres.append(fila)

    return trimestres


def _valor(serie: dict, fecha: str) -> Optional[int]:
    """Extrae el valor de una fecha dada, o None si no existe."""
    entrada = serie.get(fecha)
    if entrada is None:
        return None
    val = entrada.get("val")
    if val is None:
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def tiene_trimestre_reciente(trimestres: list, meses_max: int = 9) -> bool:
    """
    Compruebo si el trimestre más reciente es de hace menos de N meses.
    Si no lo es, la empresa probablemente ha desaparecido o dejado de
    presentar informes y la marco como inactiva (marcar_sin_datos).
    """
    if not trimestres:
        return False

    fecha_mas_reciente = max(
        t["fecha_fin"] for t in trimestres if t.get("fecha_fin")
    )
    if not fecha_mas_reciente:
        return False

    hoy = date.today()
    diferencia_meses = (
        (hoy.year - fecha_mas_reciente.year) * 12 +
        (hoy.month - fecha_mas_reciente.month)
    )
    return diferencia_meses <= meses_max


def asegurar_clave_cierre(conn):
    """
    Paso a (empresa_id, fecha_fin) la clave única de una base creada con el
    schema anterior, que usaba (empresa_id, anio_fiscal, trimestre). Antes
    quito los trimestres repetidos: de dos filas con el mismo cierre (o a
    pocos días) conservo la que tiene texto y, si no, la más nueva.
    """
    cur = conn.cursor()
    try:
        cur.execute("select 1 from pg_constraint where conname = 'metricas_trimestrales_cierre_key' "
                    "and conrelid = 'metricas_trimestrales'::regclass")
        if not cur.fetchone():
            cur.execute(
                """
                delete from metricas_trimestrales a using metricas_trimestrales b
                where a.empresa_id = b.empresa_id and a.id <> b.id
                  and abs(a.fecha_fin - b.fecha_fin) <= %s
                  and (b.texto_mda is not null, b.id) > (a.texto_mda is not null, a.id)
                """, (TOLERANCIA_CIERRE_DIAS,))
            log.info(f"Trimestres repetidos eliminados: {cur.rowcount}")
            cur.execute(
                """
                alter table metricas_trimestrales
                    alter column fecha_fin set not null,
                    drop constraint if exists metricas_trimestrales_empresa_id_anio_fiscal_trimestre_key,
                    add constraint metricas_trimestrales_cierre_key unique (empresa_id, fecha_fin)
                """)
        conn.commit()
    finally:
        cur.close()


def guardar_trimestres(conn, empresa_id: int, trimestres: list) -> int:
    """
    Inserta los trimestres en metricas_trimestrales.
    on conflict do update para actualizar si la SEC corrige datos históricos
    (pasa cuando una empresa presenta una enmienda al 10-Q).

    La fila se identifica por su fecha de cierre, que no cambia nunca. Antes
    era por año y trimestre fiscal, y esas etiquetas se mueven: al llegar el
    10-Q de septiembre de 2026, el de 2025 heredaba su etiqueta y uno de los
    dos se perdía.

    Si ya tengo ese trimestre con la fecha a unos días de distancia, respeto
    la que hay: así no aparece dos veces.
    """
    if not trimestres:
        return 0

    cur = conn.cursor()
    try:
        cur.execute("select fecha_fin from metricas_trimestrales where empresa_id = %s", (empresa_id,))
        guardadas = [f for (f,) in cur.fetchall()]

        def cierre(fecha):
            cercanas = [g for g in guardadas if abs((g - fecha).days) <= TOLERANCIA_CIERRE_DIAS]
            return min(cercanas, key=lambda g: abs((g - fecha).days), default=fecha)

        filas = [
            (
                empresa_id,
                t["anio_fiscal"],
                t["trimestre"],
                t.get("fecha_inicio"),
                cierre(t["fecha_fin"]),
                t.get("revenue"),
                t.get("gross_profit"),
                t.get("net_income"),
                t.get("operating_cash_flow"),
                t.get("accounts_receivable"),
                t.get("shares_outstanding"),
            )
            for t in trimestres
        ]

        execute_values(
            cur,
            """
            insert into metricas_trimestrales (
                empresa_id, anio_fiscal, trimestre,
                fecha_inicio, fecha_fin,
                revenue, gross_profit, net_income,
                operating_cash_flow, accounts_receivable,
                shares_outstanding
            )
            values %s
            on conflict (empresa_id, fecha_fin)
            do update set
                anio_fiscal         = EXCLUDED.anio_fiscal,
                trimestre           = EXCLUDED.trimestre,
                fecha_inicio        = EXCLUDED.fecha_inicio,
                revenue             = EXCLUDED.revenue,
                gross_profit        = EXCLUDED.gross_profit,
                net_income          = EXCLUDED.net_income,
                operating_cash_flow = EXCLUDED.operating_cash_flow,
                accounts_receivable = EXCLUDED.accounts_receivable,
                shares_outstanding  = EXCLUDED.shares_outstanding
            """,
            filas,
        )

        conn.commit()
        return len(filas)

    except Exception as e:
        conn.rollback()
        log.error(f"Error guardando trimestres para empresa {empresa_id}: {e}")
        raise
    finally:
        cur.close()


def marcar_sin_datos(conn, empresa_id: int, motivo: str):
    """
    Si la empresa no tiene datos XBRL o no tiene trimestre reciente,
    la marco como inactiva con el motivo exacto. Este es EL punto de
    baja del sistema (el trigger del schema original se eliminó por
    redundante y por marcar bajas falsas durante backfills desordenados).
    """
    cur = conn.cursor()
    try:
        cur.execute(
            """
            update empresas set
                activa      = false,
                estado      = 'descartada',
                fecha_baja  = now(),
                motivo_baja = %s
            where id = %s and activa = true
            """,
            (motivo, empresa_id)
        )
        conn.commit()
    finally:
        cur.close()


def guardar_sic(conn, empresa_id: int, sic: str, sic_desc: str):
    """
    Guarda el SIC en la tabla empresas. Solo actualizo si el campo
    está vacío — no quiero pisar un SIC que ya tuviera puesto a mano.
    """
    if not sic:
        return
    cur = conn.cursor()
    try:
        cur.execute(
            """
            update empresas set sic = %s, sector = %s
            where id = %s and (sic is null or sic = '')
            """,
            (str(sic), sic_desc, empresa_id)
        )
        conn.commit()
    except Exception as e:
        conn.rollback()
        log.warning(f"No pude guardar SIC para empresa {empresa_id}: {e}")
    finally:
        cur.close()


def empresa_tiene_sic(conn, empresa_id: int) -> bool:
    """Compruebo si ya tengo el SIC antes de gastar otra llamada a la SEC."""
    cur = conn.cursor()
    try:
        cur.execute("select sic from empresas where id = %s", (empresa_id,))
        row = cur.fetchone()
        return row is not None and row[0] not in (None, "")
    finally:
        cur.close()


def enriquecer_empresa(conn, empresa_id: int, cik: str, ventana: int, leer_informe: bool = False) -> str:
    """
    Proceso completo para una empresa:
    1. Descargo el SIC (código de sector) si no lo tengo aún
    2. Descargo el companyfacts de la SEC (con leer_informe, si le falta el
       último 10-Q lo completo con el propio informe: cuesta una o dos
       peticiones más, así que solo lo pido para las candidatas)
    3. Extraigo los trimestres
    4. Compruebo que el último trimestre es reciente
    5. Si no lo es, la marco como inactiva
    6. Si sí, guardo los trimestres

    Devuelvo un string con el resultado para el log.
    """
    if not empresa_tiene_sic(conn, empresa_id):
        sic_data = descargar_sic(cik)
        if sic_data:
            guardar_sic(conn, empresa_id, sic_data.get("sic"), sic_data.get("sic_description"))
        # Pausa extra porque esto es una llamada HTTP adicional a la SEC
        time.sleep(PAUSA_ENTRE_REQUESTS)

    facts = descargar_companyfacts(cik)

    if facts is None:
        marcar_sin_datos(conn, empresa_id, "Sin datos XBRL en la SEC")
        return "sin_xbrl"

    if leer_informe:
        completar_con_ultimo_10q(facts, cik)

    trimestres = construir_trimestres(facts, ventana)

    if not trimestres:
        marcar_sin_datos(conn, empresa_id, "XBRL existe pero sin datos trimestrales útiles")
        return "sin_trimestres"

    if not tiene_trimestre_reciente(trimestres):
        # Esta empresa no ha presentado informes recientes.
        # Guardo igual los trimestres históricos porque me son útiles
        # para el backtest, pero la marco como inactiva para que el
        # pipeline de producción la ignore.
        guardar_trimestres(conn, empresa_id, trimestres)
        marcar_sin_datos(
            conn, empresa_id,
            f"Último trimestre: {max(t['fecha_fin'] for t in trimestres if t.get('fecha_fin'))} "
            f"— sin datos recientes, posible empresa desaparecida"
        )
        return "inactiva"

    n = guardar_trimestres(conn, empresa_id, trimestres)
    return f"ok:{n}"


def obtener_empresas_pendientes(conn, limite: Optional[int] = None,
                                reprocesar: bool = False,
                                candidatas: bool = False) -> list:
    """
    En modo normal: empresas activas que aún no tienen métricas o cuyo
    último trimestre tiene más de 90 días — necesitan actualización.

    En modo --reprocesar: todas las empresas activas que YA tienen
    trimestres guardados, para aplicarles la lógica nueva del extractor.

    En modo --candidatas: como el normal, pero solo las que ya pasaron la
    Capa 1. Son ~100 y no ~3.000, así que cabe en cada pasada: sin el
    trimestre nuevo en la base, su 10-Q no tiene dónde guardarse.

    Consulto la tabla empresas directamente, no la vista empresas_activas:
    las vistas con select * congelan sus columnas al crearse y ya me
    dieron un susto con la columna 'bolsa'. Además uso solo activa=true
    (sin filtrar por estado): una empresa descartada por la Capa 1 sigue
    mereciendo datos frescos — si sus números cambian, la Capa 1 la
    reevaluará con datos de verdad, no con un snapshot congelado.
    """
    cur = conn.cursor()
    try:
        if reprocesar:
            query = """
                select distinct e.id, e.cik, e.ticker, e.nombre
                from empresas e
                join metricas_trimestrales m on m.empresa_id = e.id
                where e.activa = true
                order by e.id
            """
        else:
            solo_candidatas = "and e.estado in ('filtros_ok', 'scoring_ok')" if candidatas else ""
            query = f"""
                select e.id, e.cik, e.ticker, e.nombre
                from empresas e
                where e.activa = true
                {solo_candidatas}
                and not exists (
                    select 1 from metricas_trimestrales mt
                    where mt.empresa_id = e.id
                    and mt.fecha_fin > now() - interval '90 days'
                )
                order by e.primera_deteccion desc
            """
        if limite:
            query += f" limit {limite}"

        cur.execute(query)
        return cur.fetchall()
    finally:
        cur.close()


def main():
    parser = argparse.ArgumentParser(
        description="Enriquece empresas con métricas XBRL de la SEC"
    )
    parser.add_argument(
        "--cik",
        type=str,
        help="Procesa solo este CIK (para depurar)"
    )
    parser.add_argument(
        "--limite",
        type=int,
        help="Máximo de empresas a procesar en esta ejecución"
    )
    parser.add_argument(
        "--ventana",
        type=int,
        default=12,
        help="Trimestres históricos a descargar por empresa (default: 12)"
    )
    parser.add_argument(
        "--reprocesar",
        action="store_true",
        help="Reprocesa las empresas que ya tienen trimestres guardados "
             "(para aplicar fixes del extractor sin rehacer el backfill)"
    )
    parser.add_argument(
        "--candidatas",
        action="store_true",
        help="Solo las que pasaron la Capa 1 y tienen el último trimestre "
             "caducado (lo que lanza el orquestador en cada pasada)"
    )
    args = parser.parse_args()

    conn = conectar_db()

    try:
        asegurar_columnas(conn)
        asegurar_clave_cierre(conn)
        if args.cik:
            # Modo debug: proceso solo una empresa.
            # Normalizo el CIK con la misma regla que el loader para
            # asegurar que casa con lo que hay en la base de datos.
            cik = normalizar_cik(args.cik)
            if not cik:
                log.error(f"CIK inválido: {args.cik}")
                return
            cur = conn.cursor()
            cur.execute("select id, cik, ticker, nombre from empresas where cik = %s", (cik,))
            empresa = cur.fetchone()
            cur.close()

            if not empresa:
                log.error(f"CIK {cik} no encontrado en la base de datos")
                return

            empresas = [empresa]
        else:
            empresas = obtener_empresas_pendientes(conn, args.limite, args.reprocesar, args.candidatas)

        log.info(f"Empresas a procesar: {len(empresas)}")

        contadores = {"ok": 0, "sin_xbrl": 0, "sin_trimestres": 0, "inactiva": 0, "error": 0}

        for i, (empresa_id, cik, ticker, nombre) in enumerate(empresas, 1):
            try:
                resultado = enriquecer_empresa(
                    conn, empresa_id, cik, args.ventana, leer_informe=bool(args.candidatas or args.cik)
                )

                # Cuento resultados por tipo
                tipo = resultado.split(":")[0]
                contadores[tipo] = contadores.get(tipo, 0) + 1

                if i % 50 == 0:
                    log.info(
                        f"Progreso: {i}/{len(empresas)} — "
                        f"ok: {contadores['ok']} | "
                        f"inactivas: {contadores['inactiva']} | "
                        f"sin datos: {contadores['sin_xbrl']}"
                    )

                # Respeto el rate limit de la SEC
                time.sleep(PAUSA_ENTRE_REQUESTS)

            except Exception as e:
                log.error(f"Error procesando {ticker} (CIK {cik}): {e}")
                contadores["error"] += 1
                # No paro el proceso completo por un error individual, pero sin
                # base no hay nada que hacer con las que quedan.
                if conn.closed:
                    log.error(f"Se perdió la conexión con la base en {i} de {len(empresas)}: paro")
                    break
                continue

        log.info(
            f"\nResumen final:\n"
            f"  Correctas:       {contadores['ok']}\n"
            f"  Inactivas:       {contadores['inactiva']}\n"
            f"  Sin XBRL:        {contadores['sin_xbrl']}\n"
            f"  Sin trimestres:  {contadores['sin_trimestres']}\n"
            f"  Errores:         {contadores['error']}"
        )

        # Que el orquestador se entere: si terminara con código 0 daría el paso
        # por bueno (23-dic: 3.254 errores de 3.342 y «terminado»).
        if conn.closed or contadores["error"] > len(empresas) * MAX_FRACCION_ERRORES:
            raise SystemExit(1)

    finally:
        conn.close()


if __name__ == "__main__":
    main()
