"""
tests/test_ticker_repetido.py — un ticker puede haber sido de otra empresa.

SMRT fue Stein Mart y hoy es SmartRent. El Detective cogía la antigua, no
encontraba su 10-Q y SmartRent se quedaba sin análisis.
"""

import sqlite3

import pytest

import detective
import ingesta_10q
import ingesta_13dg
import ingesta_8k


class _Cursor:
    """Ejecuta de verdad, en sqlite, las consultas sobre empresas; el resto, vacías."""

    def __init__(self, base):
        self.base, self.filas = base, []

    def execute(self, sql, params=()):
        es_busqueda = "from empresas" in sql and "ticker = %s" in sql
        self.filas = self.base.execute(sql.replace("%s", "?"), params).fetchall() if es_busqueda else []

    def fetchone(self):
        return self.filas[0] if self.filas else None

    def fetchall(self):
        return self.filas

    def close(self):
        pass


@pytest.fixture
def conn():
    base = sqlite3.connect(":memory:")
    base.execute("create table empresas (id int, cik text, ticker text, nombre text, sector text, "
                 "market_cap_usd int, bolsa text, activa boolean)")
    base.executemany("insert into empresas values (?, ?, ?, ?, null, null, null, ?)", [
        (98885, "0000884940", "SMRT", "STEIN MART INC", False),
        (81854, "0001837014", "SMRT", "SmartRent, Inc.", True),
        (500, "0000000500", "VIEJA", "Solo Inactiva", False),
        (82269, "0001758766", "STEM", "STEM, INC.", True),
        (98168, "0000883975", "STEM", "STEMCELLS INC", True),
    ])
    base.execute("create table insider_transactions (empresa_id int, fecha_transaccion text)")
    base.executemany("insert into insider_transactions values (?, ?)",
                     [(82269, "2026-09-29"), (98168, "2020-10-19")])

    class Conn:
        def cursor(self):
            return _Cursor(base)

        def rollback(self):
            pass

    return Conn()


def test_el_detective_lee_la_empresa_activa(conn):
    assert detective.obtener_contexto_empresa(conn, "SMRT")["empresa_id"] == 81854


def test_si_solo_hay_una_inactiva_se_sigue_encontrando(conn):
    assert detective.obtener_contexto_empresa(conn, "VIEJA")["empresa_id"] == 500


def test_con_dos_activas_gana_la_de_insiders_mas_recientes(conn):
    assert detective.obtener_contexto_empresa(conn, "STEM")["empresa_id"] == 82269


@pytest.mark.parametrize("modulo", [ingesta_10q, ingesta_13dg, ingesta_8k])
@pytest.mark.parametrize("ticker, esperada", [("SMRT", 81854), ("STEM", 82269)])
def test_las_ingestas_descargan_la_misma_empresa(conn, modulo, ticker, esperada):
    assert [f[0] for f in modulo.obtener_candidatas_finales(conn, ticker)] == [esperada]
