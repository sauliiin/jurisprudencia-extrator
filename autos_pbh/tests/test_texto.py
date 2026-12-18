"""Normalização dos valores: datas, prazos, lei, número do auto e células repetidas."""

from __future__ import annotations

from datetime import date

import pytest

from autos_pbh._texto import ler_data, ler_dias, limpar_valor, numero_do_auto, primeira_lei


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("10/11/2026 12:04", date(2026, 11, 10)),
        ("7 DE AGO. DE 2025 09:20", date(2025, 8, 7)),
        ("15 de março de 2024", date(2024, 3, 15)),
        # data impossível é ignorada e a seguinte vale
        ("31/02/2026 e 01/03/2026", date(2026, 3, 1)),
        ("7 DE XYZ DE 2025", None),
        ("", None),
    ],
)
def test_ler_data(texto: str, esperado: date | None) -> None:
    assert ler_data(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [("15 dias", 15), ("1 dia", 1), ("CONTRA ESTE DOCUMENTO: 30 DIA(S)", 30), ("", None)],
)
def test_ler_dias(texto: str, esperado: int | None) -> None:
    assert ler_dias(texto) == esperado


def test_primeira_lei_do_dispositivo() -> None:
    assert primeira_lei("Lei  10522/12 - Art. 31, Lei 8616/03") == "LEI 10522/12"
    assert primeira_lei("DECRETO 14060/10, ART. 2º") == ""


def test_numero_do_auto() -> None:
    assert numero_do_auto("AUTO DE INFRAÇÃO 20260101011AI\nDOCUMENTO DE ORIGEM: 20260138629") == "20260101011AI"
    assert numero_do_auto("DOCUMENTO DE ORIGEM: 20260138629") == ""


def test_limpar_valor_desfaz_celula_repetida() -> None:
    assert limpar_valor("  RUA A,   10 RUA A, 10 ") == "RUA A, 10"
    assert limpar_valor(": CENTRO -") == "CENTRO"
