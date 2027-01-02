"""Trimestres que la empresa no publica sueltos: se calculan restando acumulados (31-dic-2026)."""

from datetime import date

import enriquecedor_xbrl as X

VENTAS = "Revenues"
CAJA = "NetCashProvidedByUsedInOperatingActivities"
FIN = {1: "2025-03-31", 2: "2025-06-30", 3: "2025-09-30", 4: "2025-12-31"}
PRESENTADO = {1: "2025-05-05", 2: "2025-08-05", 3: "2025-11-05", 4: "2026-02-25"}


def dato(inicio, fin, val, trimestre, presentado=None, fy=2025):
    fp = "FY" if trimestre == 4 else f"Q{trimestre}"
    return {"start": inicio, "end": fin, "val": val, "fy": fy, "fp": fp,
            "form": "10-K" if trimestre == 4 else "10-Q", "filed": presentado or PRESENTADO[trimestre]}


def ventas_2025():
    """100, 110 y 120 sueltos, 330 en nueve meses y 500 en el año: el cuarto son 170."""
    return [dato("2025-01-01", FIN[1], 100, 1),
            dato("2025-04-01", FIN[2], 110, 2), dato("2025-01-01", FIN[2], 210, 2),
            dato("2025-07-01", FIN[3], 120, 3), dato("2025-01-01", FIN[3], 330, 3),
            dato("2025-01-01", FIN[4], 500, 4)]


def facts(**etiquetas):
    return {"facts": {"us-gaap": {e: {"units": {"USD": d}} for e, d in etiquetas.items()}}}


def filas(f):
    return {t["fecha_fin"]: t for t in X.construir_trimestres(f, 12)}


def resta(datos):
    return X.trimestres_por_resta(facts(Revenues=datos), [VENTAS], solo_cuarto=True)


def test_el_cuarto_trimestre_es_el_anio_menos_nueve_meses():
    cuarto = filas(facts(Revenues=ventas_2025()))[date(2025, 12, 31)]
    assert cuarto["revenue"] == 170
    assert (cuarto["anio_fiscal"], cuarto["trimestre"]) == (2025, 4)
    assert cuarto["fecha_inicio"] == date(2025, 10, 1)


def test_el_margen_del_cuarto_sale_del_coste_si_no_hay_margen_publicado():
    coste = [{**d, "val": d["val"] // 2} for d in ventas_2025()]
    assert filas(facts(Revenues=ventas_2025(), CostOfRevenue=coste))[date(2025, 12, 31)]["gross_profit"] == 85


def test_la_caja_se_calcula_en_todos_los_trimestres():
    # Los 10-Q solo publican el acumulado: suelto está solo el primero.
    caja = [dato("2025-01-01", FIN[n], v, n) for n, v in ((1, -10), (2, -15), (3, 5), (4, 25))]
    f = filas(facts(Revenues=ventas_2025(), **{CAJA: caja}))
    assert [f[d]["operating_cash_flow"] for d in sorted(f)] == [-10, -5, 20, 20]


def test_si_el_cuarto_esta_publicado_no_se_calcula():
    datos = ventas_2025() + [dato("2025-10-01", "2025-12-28", 168, 4)]
    f = filas(facts(Revenues=datos))
    assert len(f) == 4 and f[date(2025, 12, 28)]["revenue"] == 168


def test_sin_los_nueve_meses_no_hay_cuarto():
    datos = [d for d in ventas_2025() if (d["start"], d["end"]) != ("2025-01-01", FIN[3])]
    assert date(2025, 12, 31) not in filas(facts(Revenues=datos))


def test_descarta_si_el_10k_rehace_las_cifras_del_anio_anterior():
    # Vende un negocio: el 10-K da 2024 y 2025 sin él; los nueve meses aún lo incluyen.
    anterior = dato("2024-01-01", "2024-12-31", 400, 4, "2025-02-25", 2024)
    datos = ventas_2025() + [anterior, {**anterior, "val": 250, "filed": PRESENTADO[4], "fy": 2025}]
    assert resta(datos)[FIN[4]] is None
    assert date(2025, 12, 31) not in filas(facts(Revenues=datos))


def test_descarta_si_solo_se_ha_rehecho_uno_de_los_dos_acumulados():
    nuevo = dato("2025-01-01", FIN[4], 380, 4, "2027-02-25", 2026)
    assert resta(ventas_2025() + [nuevo])[FIN[4]] is None


def test_vuelve_a_valer_cuando_se_han_rehecho_los_dos():
    datos = [d for d in ventas_2025() if d["start"] == "2025-01-01" and d["end"] in (FIN[3], FIN[4])]
    datos += [dato("2025-01-01", FIN[3], 240, 3, "2026-11-05", 2026), dato("2025-01-01", FIN[4], 380, 4, "2027-02-25", 2026)]
    assert resta(datos)[FIN[4]]["val"] == 140


def test_descarta_si_los_trimestres_publicados_no_suman_el_acumulado():
    datos = ventas_2025()
    datos[0] = {**datos[0], "val": 60}
    assert resta(datos)[FIN[4]] is None


def test_un_redondeo_no_es_una_cifra_rehecha():
    assert resta(ventas_2025() + [dato("2025-01-01", FIN[4], 501, 4, "2027-02-25", 2026)])[FIN[4]]["val"] == 171


def test_ventas_negativas_no_se_guardan_y_un_resultado_negativo_si():
    datos = ventas_2025()
    datos[-1] = {**datos[-1], "val": 300}
    assert date(2025, 12, 31) not in filas(facts(Revenues=datos))
    f = filas(facts(Revenues=ventas_2025(), NetIncomeLoss=datos))
    assert f[date(2025, 12, 31)]["net_income"] == -30


def test_la_etiqueta_del_cuarto_sigue_el_ejercicio_y_no_el_calendario():
    # Ejercicio que cierra en junio: ese trimestre es el cuarto, no el segundo.
    datos = [dato("2024-07-01", "2025-03-31", 300, 3, "2025-05-05"), dato("2024-07-01", "2025-06-30", 420, 4, "2025-08-25"),
             dato("2025-01-01", "2025-03-31", 100, 3, "2025-05-05")]
    f = filas(facts(Revenues=datos))[date(2025, 6, 30)]
    assert (f["revenue"], f["anio_fiscal"], f["trimestre"]) == (120, 2025, 4)
