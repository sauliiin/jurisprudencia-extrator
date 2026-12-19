"""Relatório de vistoria: o documento que acompanha o auto e traz as considerações fiscais.

Há dois formatos.

- SIF legado: toda página repete o cabeçalho (agenda, demanda, período da vistoria, até "Placa do
  Veículo") e termina no bloco de assinatura ("BM - NOME DO FISCAL:" seguido do fiscal, com ou sem
  a matrícula: "117468-X - NOME" ou "NOME"). As considerações são uma seção do corpo, em geral a
  última, e podem passar de uma página para a outra.
- SIF novo: seções numeradas ("06 — VISTORIA DE CAMPO", "08 — CONSIDERAÇÕES FISCAIS"), com o título
  no alto e a data de impressão no pé de cada página. O fiscal vem abaixo de "FISCAL RESPONSÁVEL
  PELO ATENDIMENTO", com "LOCAL DE TRABALHO / LOTAÇÃO" na coluna da direita.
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
_ROTULO_FISCAL_LEGADO = "BM - NOME DO FISCAL:"
_RODAPE = re.compile(r"^\s*BM - NOME DO FISCAL:")
# A matrícula do legado tem dígito verificador numérico ou X: "012345-6", "117468-X".
_MATRICULA = r"\d{5,7}-[\dX]"
_FISCAL = re.compile(rf"\b{_MATRICULA}\s+-\s+(.+?)(?=\s+{_MATRICULA}\s+-|$)")
_SEM_MATRICULA = re.compile(rf"^\s*{_MATRICULA}\s+-\s+")
_CONSIDERACOES = "consideracoes fiscais"
# Seções que podem vir depois das considerações; o texto delas não entra.
_SECOES = frozenset({"documentos fiscais lavrados", "registro fotografico", "fotos", "anexos"})

# SIF novo
_SECAO_NOVO = re.compile(r"^\s*\d{2}\s*[—–-]\s+\S")
_ROTULO_FISCAL_NOVO = "FISCAL RESPONSÁVEL PELO ATENDIMENTO"
_RODAPE_NOVO = re.compile(r"^\s*DATA E HORA DA IMPRESS", re.IGNORECASE)
_SEM_CONSIDERACOES = re.compile(r"^n[aã]o existe registro de considera", re.IGNORECASE)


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


def _abaixo_do_rotulo(pagina: Page, rotulo: str, colunas: list[str]) -> list[str]:
    """O valor na linha abaixo de cada ocorrência do rótulo, até a coluna seguinte na mesma altura."""
    achados = sorted(pagina.search(rotulo), key=lambda r: (round(r["top"]), r["x0"]))
    vizinhos = [r for coluna in colunas for r in pagina.search(coluna)] + achados
    valores = []
    for r in achados:
        direita = min(
            (v["x0"] for v in vizinhos if abs(v["top"] - r["top"]) < 3 and v["x0"] > r["x1"]),
            default=pagina.width,
        )
        altura = r["bottom"] - r["top"]
        caixa = (max(r["x0"] - 1, 0), r["bottom"] + 0.5, direita - 1, min(r["bottom"] + 1.8 * altura, pagina.height))
        # Só a primeira linha com texto: logo abaixo pode vir a linha da assinatura ("____").
        linhas = [
            " ".join(ln.replace("_", " ").split()) for ln in (pagina.crop(caixa).extract_text() or "").splitlines()
        ]
        valor = next((ln for ln in linhas if ln), "")
        if valor:
            valores.append(valor)
    return valores


def _so_o_nome(valor: str) -> str:
    """ "117468-X - NOME DO FISCAL" ou "NOME DO FISCAL" viram "NOME DO FISCAL"."""
    return _SEM_MATRICULA.sub("", valor).strip(" -")


def _paragrafos(linhas: list[_Linha]) -> str:
    """Linhas em parágrafos: espaço maior que uma linha entre duas linhas da mesma página separa."""
    paragrafos: list[list[str]] = []
    anterior: _Linha | None = None
    for linha in linhas:
        novo_paragrafo = anterior is None or (
            linha.top > anterior.top and linha.top - anterior.bottom > anterior.bottom - anterior.top
        )
        if novo_paragrafo:
            paragrafos.append([])
        paragrafos[-1].append(linha.texto)
        anterior = linha
    return "\n\n".join(" ".join(p) for p in paragrafos)


def _consideracoes(corpo: list[_Linha]) -> str:
    inicio = next((i for i, ln in enumerate(corpo) if rotulo_normalizado(ln.texto) == _CONSIDERACOES), None)
    if inicio is None:
        return ""
    linhas = []
    for linha in corpo[inicio + 1 :]:
        if rotulo_normalizado(linha.texto) in _SECOES:
            break
        linhas.append(linha)
    return _paragrafos(linhas)


def _consideracoes_novo(corpo: list[_Linha]) -> str:
    inicio = next(
        (
            i
            for i, ln in enumerate(corpo)
            if _SECAO_NOVO.match(ln.texto) and rotulo_normalizado(ln.texto).endswith(_CONSIDERACOES)
        ),
        None,
    )
    if inicio is None:
        return ""
    linhas = []
    for linha in corpo[inicio + 1 :]:
        if _SECAO_NOVO.match(linha.texto):
            break
        linhas.append(linha)
    texto = _paragrafos(linhas)
    return "" if _SEM_CONSIDERACOES.match(texto) else texto


def _eh_novo(pagina: Page) -> bool:
    return any(_SECAO_NOVO.match(ln["text"]) for ln in pagina.extract_text_lines()[:6])


def _ler_novo(paginas: list[Page]) -> RelatorioVistoria:
    corpo: list[_Linha] = []
    fiscais: list[str] = []
    for pagina in paginas:
        for ln in pagina.extract_text_lines():
            texto = ln["text"].strip()
            if texto == _TITULO or _RODAPE_NOVO.match(texto):
                continue
            corpo.append(_Linha(texto, ln["top"], ln["bottom"]))
        fiscais += _abaixo_do_rotulo(pagina, _ROTULO_FISCAL_NOVO, ["LOCAL DE TRABALHO"])
    nomes = tuple(dict.fromkeys(fiscais))
    return RelatorioVistoria(
        reconhecido=True,
        consideracoes_fiscais=_consideracoes_novo(corpo),
        fiscal_responsavel=nomes[0] if nomes else "",
        nomes_fiscais=nomes,
        autos_lavrados=tuple(dict.fromkeys(NUMERO_AUTO.findall("\n".join(ln.texto for ln in corpo)))),
    )


def ler_relatorio_vistoria(conteudo: bytes) -> RelatorioVistoria:
    """Lê as considerações fiscais, o fiscal, o contato e os autos lavrados (SIF legado ou novo).

    As considerações voltam como estão no PDF, com os nomes. Levanta ``PdfInvalido`` se o arquivo
    não for um PDF legível.
    """
    with abrir(conteudo, paginas_max=PAGINAS_MAX) as pdf:
        if not pdf.pages or not pdf.pages[0].search(_TITULO):
            return RelatorioVistoria(reconhecido=False)
        if _eh_novo(pdf.pages[0]):
            return _ler_novo(list(pdf.pages))
        corpo: list[_Linha] = []
        rodape: list[str] = []
        fiscais: list[str] = []
        contato = ""
        for pagina in pdf.pages:
            linhas = pagina.extract_text_lines()
            cabecalho = linhas[:_LINHAS_CABECALHO]
            inicio = next((i + 1 for i, ln in enumerate(cabecalho) if _FIM_CABECALHO in ln["text"]), 0)
            fim = next((i for i, ln in enumerate(linhas) if _RODAPE.match(ln["text"])), len(linhas))
            corpo += [_Linha(ln["text"].strip(), ln["top"], ln["bottom"]) for ln in linhas[inicio:fim]]
            rodape += [ln["text"] for ln in linhas[fim:]]
            # Pela posição: abaixo de cada rótulo, com ou sem a matrícula.
            fiscais += [_so_o_nome(v) for v in _abaixo_do_rotulo(pagina, _ROTULO_FISCAL_LEGADO, [])]
            contato = contato or _contato(pagina)

    if not fiscais:
        fiscais = [m.group(1).strip() for linha in rodape for m in _FISCAL.finditer(linha)]
    nomes = tuple(dict.fromkeys(n for n in fiscais if n))
    autos = NUMERO_AUTO.findall("\n".join(ln.texto for ln in corpo))
    return RelatorioVistoria(
        reconhecido=True,
        consideracoes_fiscais=_consideracoes(corpo),
        fiscal_responsavel=nomes[0] if nomes else "",
        nomes_fiscais=nomes,
        nome_contato=contato,
        autos_lavrados=tuple(dict.fromkeys(autos)),
    )
