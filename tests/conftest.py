"""Peças comuns: fonte de autos falsa e um PDF falso no lugar do pdfplumber (nomes fictícios)."""

from __future__ import annotations

import types
from collections.abc import Callable

import pytest

AUTO_PASSEIO = "20250000001AI"
AUTO_ART = "20250000002AN"
AUTO_FORA = "20160000003AI"

TEXTO_DO_AUTO = {
    AUTO_PASSEIO: (
        "AUTO DE INFRAÇÃO\n"
        "ATO OU FATO CONSTITUTIVO DA INFRAÇÃO\n"
        "DEIXAR DE CONSTRUIR, MANTER OU CONSERVAR EM PERFEITO 1 ESTADO O PASSEIO\n"
        "DESCRIÇÃO COMPLEMENTAR\n"
        "DISPOSITIVO LEGAL TRANSGREDIDO\n"
        "LEI 8616/03 - ART. 12"
    ),
    AUTO_ART: (
        "AUTO DE NOTIFICAÇÃO\n"
        "ATO OU FATO CONSTITUTIVO DA INFRAÇÃO\n"
        "DEIXAR DE MANTER CÓPIA DA ART NA OBRA\n"
        "DESCRIÇÃO COMPLEMENTAR\n"
        "DISPOSITIVO LEGAL TRANSGREDIDO\n"
        "LEI 7647/99 - ART. 3"
    ),
}


class FonteFalsa:
    """Fonte de autos em memória: devolve um "PDF" para os autos conhecidos e conta as consultas."""

    def __init__(self, autos: set[str] | None = None) -> None:
        self.autos = set(TEXTO_DO_AUTO) if autos is None else autos
        self.consultas: list[str] = []
        self.entrou = False

    def entrar(self) -> None:
        self.entrou = True

    def pdf_do_auto(self, auto: str) -> bytes | None:
        self.consultas.append(auto)
        return f"%PDF-falso {auto}".encode() if auto in self.autos else None


class PdfFalso:
    def __init__(self, texto: str) -> None:
        self.pages = [types.SimpleNamespace(extract_text=lambda: texto, extract_tables=lambda: [])]

    def __enter__(self) -> PdfFalso:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def abrir_pdf_falso(arquivo: object) -> PdfFalso:
    """No lugar de pdfplumber.open: o "PDF" da FonteFalsa traz o número do auto no fim."""
    conteudo = arquivo.getvalue() if hasattr(arquivo, "getvalue") else b""
    auto = conteudo.decode().rsplit(" ", 1)[-1]
    return PdfFalso(TEXTO_DO_AUTO.get(auto, ""))


@pytest.fixture
def fonte() -> FonteFalsa:
    return FonteFalsa()


@pytest.fixture
def pdf_falso(monkeypatch: pytest.MonkeyPatch) -> Callable[[object], PdfFalso]:
    import baixar_e_organizar_por_ato as bo

    monkeypatch.setattr(bo.pdfplumber, "open", abrir_pdf_falso)
    return abrir_pdf_falso
