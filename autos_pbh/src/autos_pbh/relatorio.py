"""Relatório de vistoria: o documento que acompanha o auto e traz as considerações fiscais.

Toda página repete o cabeçalho (agenda, demanda, período da vistoria, até "Placa do Veículo") e
termina no bloco de assinatura ("BM - NOME DO FISCAL:" seguido de "matrícula - NOME"). As
considerações fiscais são uma seção do corpo, em geral a última, e podem passar de uma página
para a outra.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pdfplumber.page import Page

from autos_pbh._pdf import abrir
from autos_pbh._texto import NUMERO_AUTO, rotulo_normalizado
from autos_pbh.modelos import RelatorioVistoria

# O relatório cresce com as fotos anexadas; o limite só barra arquivos absurdos.
PAGINAS_MAX = 60

_TITULO = "RELATÓRIO DE VISTORIA"
_FIM_CABECALHO = "Placa do Veículo"
_LINHAS_CABECALHO = 12
_RODAPE = re.compile(r"^\s*BM - NOME DO FISCAL:")
_FISCAL = re.compile(r"\b\d{5,7}-\d\s+-\s+(.+?)(?=\s+\d{5,7}-\d\s+-|$)")
_CONSIDERACOES = "consideracoes fiscais"
# Seções que podem vir depois das considerações; o texto delas não entra.
_SECOES = frozenset({"documentos fiscais lavrados", "registro fotografico", "fotos", "anexos"})


@dataclass(frozen=True, slots=True)
class _Linha:
    texto: str
    top: float
    bottom: float


def _contato(pagina: Page) -> str:
    """Valor abaixo do rótulo "Contato:", sem o CPF da coluna ao lado."""
    for rotulo in pagina.search("Contato:"):
        cpf = [r for r in pagina.search("CPF:") if abs(r["top"] - rotulo["top"]) < 3 and r["x0"] > rotulo["x1"]]
        direita = min((r["x0"] for r in cpf), default=pagina.width) - 1
        altura = rotulo["bottom"] - rotulo["top"]
        caixa = (max(rotulo["x0"] - 1, 0), rotulo["bottom"] + 0.5, direita, rotulo["bottom"] + 1.8 * altura)
        valor = pagina.crop(caixa).extract_text() or ""
        return " ".join(valor.split())
    return ""


def _consideracoes(corpo: list[_Linha]) -> str:
    inicio = next((i for i, ln in enumerate(corpo) if rotulo_normalizado(ln.texto) == _CONSIDERACOES), None)
    if inicio is None:
        return ""
    paragrafos: list[list[str]] = []
    anterior: _Linha | None = None
    for linha in corpo[inicio + 1 :]:
        if rotulo_normalizado(linha.texto) in _SECOES:
            break
        # Espaço maior que uma linha entre duas linhas da mesma página: começa outro parágrafo.
        novo_paragrafo = anterior is None or (
            linha.top > anterior.top and linha.top - anterior.bottom > anterior.bottom - anterior.top
        )
        if novo_paragrafo:
            paragrafos.append([])
        paragrafos[-1].append(linha.texto)
        anterior = linha
    return "\n\n".join(" ".join(p) for p in paragrafos)


def ler_relatorio_vistoria(conteudo: bytes) -> RelatorioVistoria:
    """Lê as considerações fiscais, os nomes dos fiscais, o contato e os autos lavrados.

    As considerações voltam como estão no PDF, com os nomes: quem usa o resultado deve ocultar
    ``nomes_fiscais`` (``ocultar_nomes``) antes de mostrar o texto. Levanta ``PdfInvalido`` se o
    arquivo não for um PDF legível.
    """
    with abrir(conteudo, paginas_max=PAGINAS_MAX) as pdf:
        if not pdf.pages or not pdf.pages[0].search(_TITULO):
            return RelatorioVistoria(reconhecido=False)
        corpo: list[_Linha] = []
        rodape: list[str] = []
        contato = ""
        for pagina in pdf.pages:
            linhas = pagina.extract_text_lines()
            cabecalho = linhas[:_LINHAS_CABECALHO]
            inicio = next((i + 1 for i, ln in enumerate(cabecalho) if _FIM_CABECALHO in ln["text"]), 0)
            fim = next((i for i, ln in enumerate(linhas) if _RODAPE.match(ln["text"])), len(linhas))
            corpo += [_Linha(ln["text"].strip(), ln["top"], ln["bottom"]) for ln in linhas[inicio:fim]]
            rodape += [ln["text"] for ln in linhas[fim:]]
            contato = contato or _contato(pagina)

    fiscais = [m.group(1).strip() for linha in rodape for m in _FISCAL.finditer(linha)]
    autos = NUMERO_AUTO.findall("\n".join(ln.texto for ln in corpo))
    return RelatorioVistoria(
        reconhecido=True,
        consideracoes_fiscais=_consideracoes(corpo),
        nomes_fiscais=tuple(dict.fromkeys(fiscais)),
        nome_contato=contato,
        autos_lavrados=tuple(dict.fromkeys(autos)),
    )
