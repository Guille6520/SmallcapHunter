"""Un 10-Q presentado que la SEC aún no ha añadido a companyfacts (VIRC, dic-2026)."""

from datetime import date

import pytest

import enriquecedor_xbrl as X

INFORME = {"accession": "0001-26-000009", "fecha_filing": "2026-12-07",
           "fecha_cierre": "2026-10-31", "documento": "virc-20261031.htm"}

XML = b"""<?xml version="1.0"?>
<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:us-gaap="http://fasb.org/us-gaap/2026"
      xmlns:dei="http://xbrl.sec.gov/dei/2026" xmlns:virc="http://virco.com/2026"
      xmlns:xbrldi="http://xbrl.org/2006/xbrldi">
  <context id="tri"><entity><identifier scheme="x">1</identifier></entity>
    <period><startDate>2026-08-01</startDate><endDate>2026-10-31</endDate></period></context>
  <context id="nueve"><entity><identifier scheme="x">1</identifier></entity>
    <period><startDate>2026-02-01</startDate><endDate>2026-10-31</endDate></period></context>
  <context id="hoy"><entity><identifier scheme="x">1</identifier></entity>
    <period><instant>2026-10-31</instant></period></context>
  <context id="seg"><entity><identifier scheme="x">1</identifier>
      <segment><xbrldi:explicitMember dimension="a">b</xbrldi:explicitMember></segment></entity>
    <period><startDate>2026-08-01</startDate><endDate>2026-10-31</endDate></period></context>
  <unit id="usd"><measure>iso4217:USD</measure></unit>
  <unit id="porAccion"><divide><unitNumerator><measure>iso4217:USD</measure></unitNumerator>
    <unitDenominator><measure>shares</measure></unitDenominator></divide></unit>
  <dei:DocumentFiscalYearFocus contextRef="nueve">2027</dei:DocumentFiscalYearFocus>
  <dei:DocumentFiscalPeriodFocus contextRef="nueve">Q3</dei:DocumentFiscalPeriodFocus>
  <us-gaap:Revenues contextRef="tri" unitRef="usd">46740000</us-gaap:Revenues>
  <us-gaap:Revenues contextRef="nueve" unitRef="usd">164898000</us-gaap:Revenues>
  <us-gaap:Revenues contextRef="seg" unitRef="usd">11</us-gaap:Revenues>
  <us-gaap:NetIncomeLoss contextRef="tri" unitRef="usd">-3181000</us-gaap:NetIncomeLoss>
  <us-gaap:EarningsPerShareBasic contextRef="tri" unitRef="porAccion">-0.2</us-gaap:EarningsPerShareBasic>
  <us-gaap:AccountsReceivableNetCurrent contextRef="hoy" unitRef="usd">15876000</us-gaap:AccountsReceivableNetCurrent>
  <virc:Mesas contextRef="tri" unitRef="usd">5</virc:Mesas>
</xbrl>"""


def _facts(accn="0001-26-000005"):
    return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {"start": "2026-05-01", "end": "2026-07-31", "val": 87466000, "accn": accn,
         "fy": 2027, "fp": "Q2", "form": "10-Q", "filed": "2026-09-08"}]}}}}}


class _R:
    def __init__(self, contenido=XML, error=None):
        self.content, self.error = contenido, error

    def raise_for_status(self):
        if self.error:
            raise self.error


@pytest.fixture
def sec(monkeypatch):
    urls = []
    monkeypatch.setattr(X, "obtener_ultimo_10q", lambda cik: dict(INFORME))
    monkeypatch.setattr(X.time, "sleep", lambda s: None)
    monkeypatch.setattr(X.requests, "get", lambda url, **k: urls.append(url) or _R())
    return urls


def test_el_trimestre_que_falta_sale_del_propio_informe(sec):
    facts = _facts()
    assert X.completar_con_ultimo_10q(facts, "0000751365") is True
    assert sec == ["https://www.sec.gov/Archives/edgar/data/751365/000126000009/virc-20261031_htm.xml"]
    nuevo, anterior = X.construir_trimestres(facts, 12)
    assert (nuevo["fecha_inicio"], nuevo["fecha_fin"]) == (date(2026, 8, 1), date(2026, 10, 31))
    assert (nuevo["anio_fiscal"], nuevo["trimestre"]) == (2027, 3)
    # El trimestre, no el acumulado de nueve meses ni la parte de un segmento.
    assert (nuevo["revenue"], nuevo["net_income"], nuevo["accounts_receivable"]) == (46740000, -3181000, 15876000)
    assert nuevo["operating_cash_flow"] is None
    assert anterior["revenue"] == 87466000


def test_si_la_sec_ya_lo_tiene_no_descargo_el_informe(sec):
    facts = _facts(accn=INFORME["accession"])
    assert X.completar_con_ultimo_10q(facts, "751365") is False
    assert sec == [] and facts == _facts(accn=INFORME["accession"])


@pytest.mark.parametrize("respuesta", [_R(error=RuntimeError("404")), _R(contenido=b"<html>no es xml")])
def test_si_el_informe_no_se_puede_leer_sigo_con_lo_que_habia(sec, monkeypatch, caplog, respuesta):
    monkeypatch.setattr(X.requests, "get", lambda url, **k: respuesta)
    facts = _facts()
    with caplog.at_level("WARNING"):
        assert X.completar_con_ultimo_10q(facts, "751365") is False
    assert facts == _facts() and "2026-10-31" in caplog.text


@pytest.mark.parametrize("leer, trimestres", [(True, 2), (False, 1)])
def test_solo_se_lee_el_informe_cuando_se_pide(sec, monkeypatch, leer, trimestres):
    monkeypatch.setattr(X, "empresa_tiene_sic", lambda c, e: True)
    monkeypatch.setattr(X, "descargar_companyfacts", lambda cik: _facts())
    monkeypatch.setattr(X, "tiene_trimestre_reciente", lambda t: True)
    monkeypatch.setattr(X, "guardar_trimestres", lambda c, e, t: len(t))
    assert X.enriquecer_empresa(None, 7, "751365", 12, leer_informe=leer) == f"ok:{trimestres}"
