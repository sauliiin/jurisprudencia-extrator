"""De onde vem o PDF de cada auto de infração citado nas decisões.

O pipeline só precisa de um objeto com dois métodos:

    entrar()           prepara o acesso (login, token); acesso recusado levanta ErroFonteAutos
    pdf_do_auto(auto)  bytes do PDF do auto (ex.: "20260025938AN"), ou None quando a fonte não o tem

A fonte é escolhida pela variável FONTE_AUTOS:

    FONTE_AUTOS=pasta:/caminho/dos/pdfs   lê <AUTO>.pdf de uma pasta (testes, autos já baixados)
    FONTE_AUTOS=conectores.meu_conector   importa o módulo e chama criar_fonte()

Sem a variável, usa conectores.sif_legado: o conector do sistema de fiscalização da prefeitura,
que fica fora do Git porque usa o login de servidor e endereços internos (veja conectores/README.md).

"None" não é erro: a decisão que só cita autos sem PDF na fonte fica de fora do acervo.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path
from typing import Protocol

PADRAO = "conectores.sif_legado"


class ErroFonteAutos(RuntimeError):
    """Acesso à fonte recusado ou impossível: sem ele nenhuma consulta funciona."""


class ErroAcessoRecusado(ErroFonteAutos):
    """Credencial ausente ou recusada: tentar de novo não resolve e pode bloquear o usuário."""


class FonteDeAutos(Protocol):
    def entrar(self) -> None: ...

    def pdf_do_auto(self, auto: str) -> bytes | None: ...


class PastaDeAutos:
    """Fonte que lê os PDFs de uma pasta: <pasta>/<AUTO>.pdf."""

    def __init__(self, pasta: Path | str) -> None:
        self.pasta = Path(pasta)

    def entrar(self) -> None:
        if not self.pasta.is_dir():
            raise ErroFonteAutos(f"Pasta de autos não encontrada: {self.pasta}")

    def pdf_do_auto(self, auto: str) -> bytes | None:
        arquivo = self.pasta / f"{auto}.pdf"
        if not arquivo.is_file():
            return None
        conteudo = arquivo.read_bytes()
        inicio = conteudo.find(b"%PDF")
        return conteudo[inicio:] if inicio != -1 else None


def carregar_fonte(nome: str | None = None) -> FonteDeAutos:
    """A fonte configurada em FONTE_AUTOS (ou a passada aqui)."""
    nome = nome or os.environ.get("FONTE_AUTOS") or PADRAO
    if nome.startswith("pasta:"):
        return PastaDeAutos(nome.removeprefix("pasta:"))
    try:
        modulo = importlib.import_module(nome)
    except ModuleNotFoundError as erro:
        if erro.name and nome.startswith(erro.name):
            raise ErroFonteAutos(
                f"Conector de autos '{nome}' não encontrado. O de produção fica fora do Git "
                "(conectores/README.md); para testar, use FONTE_AUTOS=pasta:<pasta com <AUTO>.pdf>."
            ) from None
        raise
    criar = getattr(modulo, "criar_fonte", None)
    if criar is None:
        raise ErroFonteAutos(f"O conector '{nome}' não tem a função criar_fonte().")
    fonte: FonteDeAutos = criar()
    return fonte
