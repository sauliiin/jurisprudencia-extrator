"""Leitura dos autos fiscais e dos relatórios de vistoria da Prefeitura de Belo Horizonte.

Os autos vêm em dois formatos: o do SIF legado, montado em tabelas, e o do SIF novo, em duas
colunas sem tabelas. ``ler_auto`` reconhece o formato e devolve os mesmos campos para os dois.
``ler_relatorio_vistoria`` lê as considerações fiscais do relatório que acompanha o auto.
"""

from autos_pbh.auto import ler_auto
from autos_pbh.erros import PdfInvalido
from autos_pbh.modelos import DadosAuto, Formato, RelatorioVistoria
from autos_pbh.nomes import MARCADOR, ocultar_nomes, padrao_nome
from autos_pbh.relatorio import ler_relatorio_vistoria

__version__ = "0.1.0"

__all__ = [
    "MARCADOR",
    "DadosAuto",
    "Formato",
    "PdfInvalido",
    "RelatorioVistoria",
    "ler_auto",
    "ler_relatorio_vistoria",
    "ocultar_nomes",
    "padrao_nome",
]
