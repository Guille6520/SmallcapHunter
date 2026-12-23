"""
tests/test_graficas_dashboard.py — que cada trimestre tenga su propia barra.
"""

from datetime import date

import pandas as pd


def test_cada_cierre_tiene_su_barra_y_en_orden():
    """Con el nombre fiscal de la SEC, dos trimestres pueden llamarse igual
    (NTAP: octubre de 2024 y de 2025 son «2025 Q2») y se sumaban en una barra."""
    import dashboard
    serie = pd.DataFrame({
        "fecha_fin": [date(2024, 10, 25), date(2025, 1, 24), date(2025, 10, 24)],
        "revenue": [1658, 1641, 1705],
    })
    grafico = dashboard.grafico_por_cierre(serie, "revenue")
    assert grafico.data["cierre"].tolist() == ["2024-10-25", "2025-01-24", "2025-10-24"]
    assert grafico.data["valor"].tolist() == [1658, 1641, 1705]
    assert grafico.to_dict()["encoding"]["x"]["field"] == "cierre"
