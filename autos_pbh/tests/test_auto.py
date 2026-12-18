"""Comportamento comum: documento que não é auto, arquivo que não é PDF e limite de páginas."""

from __future__ import annotations

import pytest
from pdf_sintetico import Pagina, montar_pdf

from autos_pbh import DadosAuto, Formato, PdfInvalido, ler_auto
from autos_pbh.auto import PAGINAS_MAX


def test_documento_que_nao_e_auto_volta_desconhecido_e_vazio() -> None:
    ata = Pagina().linhas(50, 50, "ATA DA SESSÃO DE JULGAMENTO", "Processo 20260000001AI em pauta.")

    auto = ler_auto(montar_pdf(ata))

    assert auto == DadosAuto(formato=Formato.DESCONHECIDO)
    assert not auto.reconhecido


def test_arquivo_que_nao_e_pdf() -> None:
    with pytest.raises(PdfInvalido, match="não é um PDF"):
        ler_auto(b"isto nao e um pdf")


def test_pdf_com_paginas_demais() -> None:
    paginas = [Pagina().texto(50, 50, "PÁGINA") for _ in range(PAGINAS_MAX + 1)]

    with pytest.raises(PdfInvalido, match=f"limite é {PAGINAS_MAX}"):
        ler_auto(montar_pdf(*paginas))
