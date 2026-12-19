"""Resultados da leitura: os campos de um auto e os de um relatório de vistoria."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class Formato(StrEnum):
    LEGADO = "legado"
    NOVO = "novo"
    DESCONHECIDO = "desconhecido"


@dataclass(frozen=True, slots=True)
class DadosAuto:
    """Campos de um auto fiscal; textos em maiúsculas, como o SIF imprime.

    ``data_lavratura`` é a data da constatação (SIF novo) ou da vistoria (SIF legado e relatório
    de orientação). ``prazo_defesa_dias`` é o prazo impresso no próprio auto, que as Juntas
    aplicam; o relatório de orientação não tem prazo. ``prazo_cumprimento_dias`` é o prazo para
    cumprimento das exigências, que só o auto de notificação (AN) tem; 0 quando é "Imediato".
    """

    formato: Formato
    numero_auto: str = ""
    autuado: str = ""
    infracao: str = ""
    dispositivo_legal_transgredido: str = ""
    lei: str = ""
    local_constatacao: str = ""
    data_lavratura: date | None = None
    prazo_defesa_dias: int | None = None
    prazo_cumprimento_dias: int | None = None

    @property
    def reconhecido(self) -> bool:
        return self.formato is not Formato.DESCONHECIDO


@dataclass(frozen=True, slots=True)
class RelatorioVistoria:
    """Campos do relatório de vistoria que acompanha o auto (SIF legado ou novo).

    ``fiscal_responsavel`` é o fiscal que atendeu a vistoria, só o nome (sem a matrícula do
    legado); ``nomes_fiscais`` traz todos os fiscais do relatório. O contato costuma ser o
    denunciante.
    """

    reconhecido: bool
    consideracoes_fiscais: str = ""
    fiscal_responsavel: str = ""
    nomes_fiscais: tuple[str, ...] = ()
    nome_contato: str = ""
    autos_lavrados: tuple[str, ...] = ()
