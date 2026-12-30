"""
tests/test_10q_trimestre.py — un 10-Q nuevo no pisa el del trimestre anterior,
dispara un análisis nuevo y no se usa para sellar uno viejo.

El fallo real (nov-2026): el informe de septiembre de OI, OFLX y ASPS se guardó en la
fila de junio porque la de septiembre aún no existía. El Auditor comprobó los análisis
de octubre contra ese texto y marcó como contradichas cifras que en junio eran correctas.
"""

import logging
from datetime import date, datetime, timedelta

import pytest

import alertas
import auditor
import enriquecedor_xbrl
import ingesta_10q
import ingesta_10q_historico
import orquestador


class _BD:
    """Conexión simulada con una tabla de trimestres: {fecha_fin: id}."""

    def __init__(self, trimestres=None, filas=()):
        self.trimestres = trimestres or {}
        self.filas = list(filas)
        self.ejecutadas = []
        self.fila = None

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.ejecutadas.append((sql, params))
        if "fecha_fin between" in sql:
            _, desde, hasta, cierre = params
            validos = [f for f in self.trimestres if desde <= f <= hasta]
            elegido = min(validos, key=lambda f: abs(f - cierre), default=None)
            self.fila = (self.trimestres[elegido], elegido.year, (elegido.month + 2) // 3) if elegido else None

    def fetchone(self):
        return self.fila

    def fetchall(self):
        return self.filas

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


JUNIO, SEPTIEMBRE = date(2026, 6, 30), date(2026, 9, 30)


# ---------- 1. cada informe en su trimestre ----------

def test_un_10q_sin_su_trimestre_no_se_empareja_con_el_anterior():
    assert ingesta_10q.encontrar_trimestre_correspondiente(_BD({JUNIO: 1}), 7, "2026-09-30") is None


def test_un_10q_se_empareja_con_el_trimestre_que_declara():
    bd = _BD({JUNIO: 1, SEPTIEMBRE: 2})
    assert ingesta_10q.encontrar_trimestre_correspondiente(bd, 7, "2026-09-30")[0] == 2
    assert ingesta_10q.encontrar_trimestre_correspondiente(bd, 7, "2026-06-30")[0] == 1


def test_el_margen_admite_semanas_fiscales_pero_no_otro_trimestre():
    assert ingesta_10q.encontrar_trimestre_correspondiente(_BD({SEPTIEMBRE: 2}), 7, "2026-09-27")[0] == 2
    assert ingesta_10q.TOLERANCIA_CIERRE_DIAS < 45, "con más margen cabría el trimestre vecino"


def test_sin_fecha_de_cierre_no_se_adivina():
    assert ingesta_10q.encontrar_trimestre_correspondiente(_BD({SEPTIEMBRE: 2}), 7, "") is None


def _correr_ingesta(monkeypatch, bd, enriquecer=lambda *a, **k: "ok:0"):
    guardados, descargas = [], []
    monkeypatch.setattr(enriquecedor_xbrl, "enriquecer_empresa", enriquecer)
    monkeypatch.setattr(ingesta_10q, "conectar_db", lambda: bd)
    monkeypatch.setattr(ingesta_10q, "asegurar_columnas", lambda c: None)
    monkeypatch.setattr(ingesta_10q, "obtener_candidatas_finales", lambda c, t: [(7, "0000000001", "OI")])
    monkeypatch.setattr(ingesta_10q, "obtener_ultimo_10q", lambda cik: {
        "accession": "acc-sep", "fecha_filing": "2026-10-28", "fecha_cierre": "2026-09-30", "documento": "d.htm"})
    monkeypatch.setattr(ingesta_10q, "descargar_y_extraer_mda",
                        lambda *a: descargas.append(a) or ("texto de septiembre", True))
    monkeypatch.setattr(ingesta_10q, "guardar_texto_mda",
                        lambda c, mid, texto, acc: guardados.append((mid, texto, acc)) or True)
    monkeypatch.setattr(ingesta_10q.time, "sleep", lambda s: None)
    monkeypatch.setattr("sys.argv", ["ingesta_10q.py"])
    ingesta_10q.main()
    return guardados, descargas


def test_la_ingesta_no_pisa_junio_con_el_informe_de_septiembre(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        guardados, descargas = _correr_ingesta(monkeypatch, _BD({JUNIO: 1}))
    assert guardados == [] and descargas == []
    assert "OI" in caplog.text and "2026-09-30" in caplog.text, "tiene que avisar, no callarse"


def test_la_ingesta_guarda_en_septiembre_con_el_numero_de_informe(monkeypatch):
    guardados, _ = _correr_ingesta(monkeypatch, _BD({JUNIO: 1, SEPTIEMBRE: 2}))
    assert guardados == [(2, "texto de septiembre", "acc-sep")]


def test_si_falta_el_trimestre_lo_carga_y_entonces_guarda(monkeypatch):
    bd = _BD({JUNIO: 1})

    def carga(conn, empresa_id, cik, ventana, leer_informe=False):
        # Solo aparece leyendo el informe: es el caso de VIRC.
        if leer_informe:
            bd.trimestres[SEPTIEMBRE] = 2

    guardados, _ = _correr_ingesta(monkeypatch, bd, carga)
    assert guardados == [(2, "texto de septiembre", "acc-sep")]


def test_si_cargarlo_falla_no_se_guarda_ni_se_rompe_la_ingesta(monkeypatch):
    def falla(*a, **k):
        raise RuntimeError("la SEC no responde")

    guardados, _ = _correr_ingesta(monkeypatch, _BD({JUNIO: 1}), falla)
    assert guardados == []


def _indice(formularios):
    """Índice de la SEC en su formato de columnas: [(form, presentado, cierre)]."""
    return {"filings": {"recent": {
        "form": [f[0] for f in formularios],
        "accessionNumber": [f"acc-{i}" for i in range(len(formularios))],
        "filingDate": [f[1] for f in formularios],
        "reportDate": [f[2] for f in formularios],
        "primaryDocument": ["d.htm"] * len(formularios),
    }}}


class _Respuesta:
    def __init__(self, status, datos=None):
        self.status_code, self.datos = status, datos

    def json(self):
        return self.datos

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_las_dos_ingestas_leen_la_fecha_de_cierre_de_la_sec(monkeypatch):
    indice = _indice([("8-K", "2026-11-01", "2026-11-01"), ("10-Q", "2026-10-28", "2026-09-30"),
                      ("10-Q", "2026-07-29", "2026-06-30")])
    monkeypatch.setattr(ingesta_10q.requests, "get", lambda *a, **k: _Respuesta(200, indice))

    assert ingesta_10q.obtener_ultimo_10q("1")["fecha_cierre"] == "2026-09-30"
    assert ingesta_10q_historico.obtener_10q_en_fecha("1", date(2026, 8, 15))["fecha_cierre"] == "2026-06-30"


def test_la_fecha_solo_avanza_y_el_embedding_solo_se_vacia_si_el_texto_cambia():
    bd = _BD()
    assert ingesta_10q.guardar_texto_mda(bd, 2, "t", "acc") is True
    sql, params = bd.ejecutadas[0]
    assert params == {"texto": "t", "accession": "acc", "id": 2}
    assert sql.count("texto_mda is distinct from") == 2, "fecha y embedding dependen de que cambie el texto"


# ---------- 2. un 10-Q nuevo dispara un análisis nuevo ----------

def test_un_10q_nuevo_dispara_el_analisis():
    bd = _BD()
    orquestador.empresas_que_necesitan_analisis(bd, corte=25, limite=10)
    sql, _ = bd.ejecutadas[0]
    assert "mt.texto_mda_fecha" in sql and "limit 1) > d.ultima" in sql


def test_una_empresa_sin_texto_no_ocupa_sitio_en_la_pasada(caplog):
    """VIRC no tenía 10-Q cargado: reservaba cuota de Gemini y aplazaba a las demás."""
    bd = _BD(filas=[(1, "VIRC", 28, "claude", False), (1, "VIRC", 28, "gemini", False),
                    (2, "PAL", 25, "claude", True), (2, "PAL", 25, "gemini", True)])
    with caplog.at_level("WARNING"):
        pendientes = orquestador.empresas_que_necesitan_analisis(bd, corte=25, limite=1)
    assert pendientes == [(2, "PAL", 25, ["claude", "gemini"])]
    assert caplog.text.count("VIRC") == 1


def test_la_pasada_normal_carga_los_trimestres_antes_que_los_10q(monkeypatch):
    pasos = []
    monkeypatch.setattr(orquestador, "conectar_db", lambda: _BD())
    monkeypatch.setattr(orquestador, "asegurar_columnas_mda", lambda c: None)
    monkeypatch.setattr(orquestador, "ejecutar_paso", lambda n, args, critico: pasos.append(args) or True)
    for fase in ("fase_backup", "fase_cambios", "fase_seguimiento", "fase_contexto_sector"):
        monkeypatch.setattr(orquestador, fase, lambda: {})
    monkeypatch.setattr(orquestador, "fase_agentes", lambda c: {"analizadas": 0, "fallos": 0})
    monkeypatch.setattr(orquestador, "fase_auditorias", lambda c: {"auditadas": 0})
    monkeypatch.setattr(orquestador, "fase_alertas", lambda p=None: [])
    monkeypatch.setattr(orquestador, "enviar_telegram", lambda t: None)

    class Args:
        solo_agentes = False
        completo = False

    orquestador.una_pasada(Args())

    xbrl = pasos.index(["enriquecedor_xbrl.py", "--candidatas"])
    assert xbrl < pasos.index(["filtro_capa1.py"]) < pasos.index(["ingesta_10q.py"])


def test_el_modo_candidatas_no_recorre_todo_el_mercado():
    bd = _BD()
    enriquecedor_xbrl.obtener_empresas_pendientes(bd, candidatas=True)
    enriquecedor_xbrl.obtener_empresas_pendientes(bd)
    assert "'scoring_ok'" in bd.ejecutadas[0][0] and "'scoring_ok'" not in bd.ejecutadas[1][0]


# ---------- un corte de red no da de baja a nadie ----------

def test_sin_xbrl_en_la_sec_devuelve_none(monkeypatch):
    monkeypatch.setattr(enriquecedor_xbrl.requests, "get", lambda *a, **k: _Respuesta(404))
    assert enriquecedor_xbrl.descargar_companyfacts("1") is None


@pytest.mark.parametrize("fallo", [503, 429, "timeout", "red"])
def test_un_fallo_de_red_no_se_confunde_con_una_empresa_sin_datos(monkeypatch, fallo):
    errores = {"timeout": enriquecedor_xbrl.requests.exceptions.Timeout(), "red": ConnectionError()}

    def get(*a, **k):
        if fallo in errores:
            raise errores[fallo]
        return _Respuesta(fallo)

    bajas = []
    monkeypatch.setattr(enriquecedor_xbrl.requests, "get", get)
    monkeypatch.setattr(enriquecedor_xbrl.time, "sleep", lambda s: None)
    monkeypatch.setattr(enriquecedor_xbrl, "empresa_tiene_sic", lambda c, e: True)
    monkeypatch.setattr(enriquecedor_xbrl, "marcar_sin_datos", lambda *a: bajas.append(a))

    with pytest.raises(RuntimeError):
        enriquecedor_xbrl.enriquecer_empresa(_BD(), 7, "1", 12)
    assert bajas == []


# ---------- 3. el Auditor no sella contra otro documento ----------

ANALISIS = datetime(2026, 10, 16, 12, 0)


@pytest.mark.parametrize("fecha_texto, cambiado", [
    (ANALISIS + timedelta(days=20), True),
    (ANALISIS - timedelta(days=20), False),
    (None, False),
])
def test_documento_cambiado(fecha_texto, cambiado):
    assert auditor.documento_cambiado({"texto_mda_fecha": fecha_texto}, ANALISIS) is cambiado


def test_el_auditor_no_llama_al_modelo_si_el_10q_cambio(monkeypatch, caplog):
    monkeypatch.setattr(auditor, "obtener_contexto_empresa", lambda c, t: {
        "empresa_id": 7, "ticker": "OI", "texto_mda_fecha": ANALISIS + timedelta(days=20)})
    monkeypatch.setattr(auditor, "obtener_analisis_detective", lambda c, e, m=None: [
        (1, "claude", {"veredicto_preliminar": "INTERESANTE"}, ANALISIS)])
    monkeypatch.setattr(auditor, "ya_auditado_por", lambda c, d, m: False)
    monkeypatch.setattr(auditor, "llamar_modelo", lambda *a: pytest.fail("no debe gastar la llamada"))

    with caplog.at_level(logging.WARNING):
        assert auditor.ejecutar_auditor(object(), "OI") == []
    assert "no lo sello" in caplog.text


def test_las_auditorias_pendientes_excluyen_las_de_otro_documento():
    bd = _BD()
    orquestador.auditorias_pendientes(bd, corte=25, limite=10)
    assert "limit 1) <= u.fecha_analisis, true)" in bd.ejecutadas[0][0]


# ---------- cada trimestre se identifica por su cierre, no por la etiqueta fiscal ----------

def _dato(inicio, fin, valor, fy, fp, presentado, form="10-Q"):
    return {"start": inicio, "end": fin, "val": valor, "form": form, "fy": fy, "fp": fp, "filed": presentado}


SEP25 = ("2025-07-01", "2025-09-30")
SEP26 = ("2026-07-01", "2026-09-30")


def _facts(**etiquetas):
    return {"facts": {"us-gaap": {k: {"units": {"USD": v}} for k, v in etiquetas.items()}}}


def _resumen(facts):
    return [(t["fecha_fin"].isoformat(), t["anio_fiscal"], t["trimestre"], t["revenue"])
            for t in enriquecedor_xbrl.construir_trimestres(facts, 12)]


def test_la_comparativa_no_borra_el_trimestre_del_anio_anterior():
    """El fallo del 22-dic: los dos septiembres salían como 2026 T3 y se perdía uno."""
    facts = _facts(Revenues=[_dato(*SEP25, 100, 2025, "Q3", "2025-11-05"),
                             _dato(*SEP25, 104, 2026, "Q3", "2026-11-05"),
                             _dato(*SEP26, 130, 2026, "Q3", "2026-11-05")])
    # El valor es el reexpresado; la etiqueta, la de su propio informe.
    assert _resumen(facts) == [("2026-09-30", 2026, 3, 130), ("2025-09-30", 2025, 3, 104)]


def test_la_etiqueta_se_busca_en_todas_las_series_de_ventas():
    """OI: la etiqueta prioritaria solo trae el trimestre viejo como comparativa."""
    facts = _facts(RevenueFromContractWithCustomerExcludingAssessedTax=[_dato(*SEP25, 100, 2026, "Q3", "2026-11-05")],
                   Revenues=[_dato(*SEP25, 100, 2025, "Q3", "2025-11-05")])
    assert _resumen(facts) == [("2025-09-30", 2025, 3, 100)]


def test_si_solo_existe_como_comparativa_se_le_resta_el_anio():
    facts = _facts(Revenues=[_dato(*SEP25, 100, 2026, "Q3", "2026-11-05")])
    assert _resumen(facts) == [("2025-09-30", 2025, 3, 100)]


def test_el_mismo_cierre_fechado_de_dos_maneras_es_un_trimestre():
    facts = _facts(Revenues=[_dato("2025-07-01", "2025-09-30", 100, 2025, "Q3", "2025-11-05"),
                             _dato("2025-07-01", "2025-10-01", 101, 2026, "Q3", "2026-11-05")])
    assert _resumen(facts) == [("2025-10-01", 2025, 3, 101)]


def _guardar(monkeypatch, guardadas, fecha_fin):
    llamadas = []
    monkeypatch.setattr(enriquecedor_xbrl, "execute_values", lambda cur, sql, filas: llamadas.append((sql, filas)))
    enriquecedor_xbrl.guardar_trimestres(_BD(filas=[(g,) for g in guardadas]), 7, [
        {"anio_fiscal": 2026, "trimestre": 2, "fecha_inicio": date(2026, 4, 1), "fecha_fin": fecha_fin}])
    return llamadas[0]


def test_se_guarda_por_fecha_de_cierre_y_sin_tocar_el_texto(monkeypatch):
    sql, filas = _guardar(monkeypatch, [], JUNIO)
    assert "on conflict (empresa_id, fecha_fin)" in sql
    assert "texto_mda" not in sql and "embedding" not in sql
    assert filas[0][4] == JUNIO


def test_si_el_trimestre_ya_esta_con_otra_fecha_cercana_no_se_duplica(monkeypatch):
    _, filas = _guardar(monkeypatch, [JUNIO - timedelta(days=2), JUNIO - timedelta(days=91)], JUNIO)
    assert filas[0][4] == JUNIO - timedelta(days=2)


# ---------- si la carga falla, el script no puede terminar como si nada ----------

@pytest.mark.parametrize("fallan, cae_la_base, codigo, procesadas", [
    (0, False, None, 10),
    (1, False, None, 10),      # un fallo suelto no tumba el paso
    (5, False, 1, 10),
    (1, True, 1, 1),           # sin conexión, no sigue con las demás
])
def test_el_codigo_de_salida_dice_si_la_carga_fallo(monkeypatch, fallan, cae_la_base, codigo, procesadas):
    bd = _BD()
    bd.closed = 0
    bd.close = lambda: None
    vistas = []

    def enriquecer(conn, empresa_id, cik, ventana, leer_informe=False):
        vistas.append(empresa_id)
        if empresa_id < fallan:
            bd.closed = int(cae_la_base)
            raise RuntimeError("fallo")
        return "ok:12"

    monkeypatch.setattr("sys.argv", ["enriquecedor_xbrl.py"])
    monkeypatch.setattr(enriquecedor_xbrl, "conectar_db", lambda: bd)
    monkeypatch.setattr(enriquecedor_xbrl, "asegurar_columnas", lambda c: None)
    monkeypatch.setattr(enriquecedor_xbrl, "asegurar_clave_cierre", lambda c: None)
    monkeypatch.setattr(enriquecedor_xbrl, "obtener_empresas_pendientes",
                        lambda *a: [(i, str(i), f"T{i}", "") for i in range(10)])
    monkeypatch.setattr(enriquecedor_xbrl, "enriquecer_empresa", enriquecer)
    monkeypatch.setattr(enriquecedor_xbrl.time, "sleep", lambda s: None)

    if codigo is None:
        enriquecedor_xbrl.main()
    else:
        with pytest.raises(SystemExit) as salida:
            enriquecedor_xbrl.main()
        assert salida.value.code == codigo
    assert len(vistas) == procesadas


# ---------- la comprobación de cada pasada ----------

TEXTO_SEP = ("For the three months ended September 30, 2026 and 2025, net sales rose. "
             "Compared with the three months ended June 30, 2026, margins fell. "
             "Our lease period ends December 31, 2031.")


def test_el_texto_dice_de_que_trimestre_es():
    assert ingesta_10q.cierre_declarado(TEXTO_SEP) == SEPTIEMBRE, "la más reciente, y no una fecha futura cualquiera"
    assert ingesta_10q.cierre_declarado("Thirteen Weeks Ended\n September 27, 2026") == date(2026, 9, 27)
    assert ingesta_10q.cierre_declarado("three months ended June 31, 2026") is None
    assert ingesta_10q.cierre_declarado("sin fechas") is None and ingesta_10q.cierre_declarado(None) is None


def test_una_fecha_futura_citada_de_pasada_no_cuenta():
    texto = TEXTO_SEP * 6 + " revenue for the period ended March 31, 2027 to be below the covenant"
    assert ingesta_10q.cierre_declarado(texto) == SEPTIEMBRE


def test_se_detecta_un_10q_en_la_fila_de_otro_trimestre():
    bd = _BD(filas=[("OI", JUNIO, TEXTO_SEP), ("BIEN", SEPTIEMBRE, TEXTO_SEP),
                    ("52S", date(2026, 9, 27), TEXTO_SEP), ("MUDO", JUNIO, "no dice nada")])
    assert alertas.leer_textos_descuadrados(bd) == [("OI", JUNIO, SEPTIEMBRE)]


def test_la_alerta_es_critica_y_dice_que_empresa():
    (a,) = alertas.evaluar({"textos_descuadrados": [("OI", JUNIO, SEPTIEMBRE)]})
    assert a.codigo == "10q_trimestre_equivocado" and a.gravedad == "critica"
    assert "OI 2026-06-30 (el texto dice 2026-09-30)" in a.mensaje
    assert alertas.evaluar({"textos_descuadrados": []}) == []


def test_la_alerta_no_vuelca_cientos_de_empresas_en_telegram():
    (a,) = alertas.evaluar({"textos_descuadrados": [(f"T{i}", JUNIO, SEPTIEMBRE) for i in range(145)]})
    assert "145 informe(s)" in a.mensaje and "y 140 más" in a.mensaje and "T5 " not in a.mensaje
