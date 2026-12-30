"""Tests de revisar_empresas.py: tickers que cambian y empresas dadas de baja por error."""

import pytest

import orquestador
import revisar_empresas as R


class _BD:
    """Base falsa: devuelve unas filas a los select y apunta los update."""

    closed = False

    def __init__(self, filas=()):
        self.filas, self.updates = list(filas), []

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        if sql.strip().startswith("update"):
            self.updates.append((" ".join(sql.split()), params))

    def fetchall(self):
        return self.filas

    def fetchone(self):
        return None

    def commit(self):
        pass

    rollback = close = commit


@pytest.fixture(autouse=True)
def sin_pausas(monkeypatch):
    monkeypatch.setattr(R, "PAUSA_ENTRE_REQUESTS", 0)


def test_la_lista_solo_cuenta_lo_que_cotiza_en_bolsa():
    filas = [[1, "A", "AAA", "Nasdaq"], [1, "A", "AAAW", "Nasdaq"], [2, "B", "BBB", "OTC"], [3, "C", "CCC", None]]
    assert R.agrupar_lista(filas) == {"0000000001": ["AAA", "AAAW"]}


@pytest.mark.parametrize("actual, tickers, esperado", [
    ("LIFE", ["ATYR"], "ATYR"),            # cambió de ticker
    ("SVC", ["SVC"], None),                # sigue igual
    ("BRK.B", ["BRK-A", "BRK-B"], None),   # mismo ticker, otra escritura
    ("USM", ["AD", "UZD"], "AD"),          # la primera es la ordinaria
    ("MOGA/MOGB", ["MOG-A", "MOG-B"], "MOG-A"),
    ("PCG", ["PCG-PE", "PCG-PA"], None),   # solo quedan preferentes: no lo toco
    ("", ["MKZR"], "MKZR"),
    (None, [], None),                      # no está en la lista
])
def test_ticker_nuevo(actual, tickers, esperado):
    assert R.ticker_nuevo(actual, tickers) == esperado


def test_al_cambiar_el_ticker_se_pide_precio_nuevo():
    bd = _BD([(7, "0000000007", "LIFE"), (8, "0000000008", "SVC")])
    assert R.actualizar_tickers(bd, {"0000000007": ["ATYR"], "0000000008": ["SVC"]}) == 1
    sql, params = bd.updates[0]
    assert params == ("ATYR", 7) and "ultimo_update = null" in sql


def test_solo_cambia_los_nombres_que_son_otros():
    bd = _BD([(1, "0000000001", "MedTech Acquisition Corp"), (2, "0000000002", "EOS ENERGY INC"), (3, "0000000003", "Otra")])
    filas = [[1, "TriSalus Life Sciences, Inc.", "TLSI", "Nasdaq"], [2, "Eos Energy, Inc.", "EOSE", "Nasdaq"]]
    assert R.actualizar_nombres(bd, R.nombres_lista(filas)) == 1
    assert bd.updates[0][1] == ("TriSalus Life Sciences, Inc.", 1)


def _con_trimestres(monkeypatch, recientes):
    guardadas = []
    monkeypatch.setattr(R, "descargar_companyfacts", lambda cik: {"cik": cik})
    monkeypatch.setattr(R, "construir_trimestres", lambda facts, v: [facts["cik"]])
    monkeypatch.setattr(R, "tiene_trimestre_reciente", lambda t: bool(t) and t[0] in recientes)
    monkeypatch.setattr(R, "guardar_trimestres", lambda conn, i, t: guardadas.append(i))
    return guardadas


def test_solo_reactiva_las_que_cotizan_y_tienen_datos_recientes(monkeypatch):
    guardadas = _con_trimestres(monkeypatch, {"0000000001", "0000000003"})
    bd = _BD([(1, "0000000001", "VIVA"), (2, "0000000002", "VIEJA"), (3, "0000000003", "NOCOTIZA")])
    cuenta = R.revisar_bajas(bd, {"0000000001": ["VIVA"], "0000000002": ["VIEJA"]})
    assert cuenta == {"revisadas": 2, "reactivadas": 1, "errores": 0}
    assert guardadas == [1] and [p for _, p in bd.updates] == [(None, 1)]


def test_si_fallan_los_trimestres_la_empresa_sigue_de_baja(monkeypatch):
    _con_trimestres(monkeypatch, {"0000000001"})

    def falla(conn, i, t):
        raise RuntimeError("base caída")

    monkeypatch.setattr(R, "guardar_trimestres", falla)
    bd = _BD([(1, "0000000001", "VIVA")])
    assert R.revisar_bajas(bd, {"0000000001": ["VIVA"]})["errores"] == 1
    assert bd.updates == []


def test_no_usa_una_lista_de_la_sec_incompleta(monkeypatch):
    class Respuesta:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [[1, "A", "AAA", "Nasdaq"]]}

    monkeypatch.setattr(R.requests, "get", lambda *a, **k: Respuesta())
    with pytest.raises(RuntimeError):
        R.descargar_lista_sec()


@pytest.mark.parametrize("completo", [True, False])
def test_solo_la_pasada_completa_revisa_las_empresas(monkeypatch, completo):
    pasos = []
    monkeypatch.setattr(orquestador, "conectar_db", lambda: _BD())
    monkeypatch.setattr(orquestador, "leer_configuracion_orquestador", lambda c: {})
    monkeypatch.setattr(orquestador, "asegurar_columnas_mda", lambda c: None)
    monkeypatch.setattr(orquestador, "ejecutar_paso", lambda n, args, critico: pasos.append(args[0]) or True)
    for fase in ("fase_backup", "fase_cambios", "fase_seguimiento", "fase_contexto_sector"):
        monkeypatch.setattr(orquestador, fase, lambda: {})
    monkeypatch.setattr(orquestador, "fase_agentes", lambda c: {"analizadas": 0, "fallos": 0})
    monkeypatch.setattr(orquestador, "fase_auditorias", lambda c: {"auditadas": 0})
    monkeypatch.setattr(orquestador, "fase_alertas", lambda p=None: [])
    monkeypatch.setattr(orquestador, "enviar_telegram", lambda t: None)

    class Args:
        solo_agentes = False

    Args.completo = completo
    orquestador.una_pasada(Args())

    if completo:
        assert pasos.index("loader_backfill.py") < pasos.index("revisar_empresas.py") < pasos.index("mercado_yfinance.py")
    else:
        assert "revisar_empresas.py" not in pasos
