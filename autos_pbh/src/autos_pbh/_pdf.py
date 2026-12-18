"""Abertura do PDF com erro próprio para arquivo ilegível ou grande demais."""

from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager

import pdfplumber
from pdfplumber.pdf import PDF
from pdfplumber.utils.exceptions import PdfminerException

from autos_pbh.erros import PdfInvalido


@contextmanager
def abrir(conteudo: bytes, *, paginas_max: int) -> Iterator[PDF]:
    """Abre o PDF em memória; recusa o que não é PDF e o que tem mais páginas que o limite."""
    try:
        with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
            if len(pdf.pages) > paginas_max:
                raise PdfInvalido(f"O PDF tem {len(pdf.pages)} páginas; o limite é {paginas_max}.")
            yield pdf
    except PdfminerException as exc:
        raise PdfInvalido("O arquivo não é um PDF legível.") from exc
