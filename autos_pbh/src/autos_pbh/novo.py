"""Auto do SIF novo (criado depois da migração): duas colunas e nenhuma tabela.

Cada rótulo ("NOME/RAZÃO SOCIAL:") tem o valor logo abaixo, e outro rótulo pode dividir a mesma
linha. O valor de um campo é o recorte entre o seu rótulo, o rótulo vizinho à direita e o
próximo rótulo (ou cabeçalho de seção, "03 - TERMOS ...") abaixo.
"""

from __future__ import annotations

import re
from typing import Any

from pdfplumber.page import Page
from pdfplumber.pdf import PDF

_ROTULO = r"(?<![\wÀ-ú])[A-ZÀ-ÚÇ][A-ZÀ-ÚÇ0-9º()/$ .-]{2,}:"
_SECAO = r"\b\d\d - [A-ZÀ-ÚÇ]"
# Rótulo de cada campo; varia com o tipo de documento (AI/AN, AT de interdição, AE de embargo, RO).
_CAMPOS = {
    "autuado": re.compile(r"NOME/RAZÃO SOCIAL:"),
    "infracao": re.compile(r"(DESCRIÇÃO DA INFRAÇÃO|ATO OU FATO CONSTITUTIVO D[AO] [A-ZÀ-ÚÇ ]+):"),
    "local_constatacao": re.compile(r"LOCAL D[AE] (CONSTATAÇÃO|EXECUÇÃO):"),
    "dispositivo_legal_transgredido": re.compile(r"DISPOSITIVO LEGAL TRANSGREDIDO:"),
    # "DATA DA CONSTATAÇÃO" nos autos; "DATA DA VISTORIA" no relatório de orientação.
    "data": re.compile(r"DATA DA (CONSTATAÇÃO|VISTORIA):"),
    "prazo": re.compile(r"PRAZO PARA DEFESA CONTRA ESTE DOCUMENTO:"),
    # Só no auto de notificação (AN).
    "cumprimento": re.compile(r"PRAZO PARA (O )?CUMPRIMENTO( DAS? EXIGÊNCIAS?)?:"),
}
# Parágrafo sem rótulo que o AT/AN põe logo abaixo do dispositivo: não faz parte dele.
_FIM_DISPOSITIVO = re.compile(r"\s*PELO PRESENTE\b.*", re.IGNORECASE | re.DOTALL)
# Relatório de orientação (RO): o assunto vem numa seção, não num rótulo.
_MOTIVO_RO = re.compile(r"^\d\d - MOTIVO DA VISTORIA\s*\n(.+?)(?:\n\d\d - |\Z)", re.MULTILINE | re.DOTALL)


def eh_formato_novo(pdf: PDF) -> bool:
    return any(pagina.search("NOME/RAZÃO SOCIAL:") for pagina in pdf.pages[:1])


def _recorte(pagina: Page, alvo: dict[str, Any], rotulos: list[dict[str, Any]], secoes: list[dict[str, Any]]) -> str:
    vizinhos = [r["x0"] for r in rotulos if abs(r["top"] - alvo["top"]) < 3 and r["x0"] > alvo["x1"]]
    direita = min(vizinhos, default=pagina.width) - 1
    abaixo = [
        r["top"]
        for r in rotulos + secoes
        if r["top"] > alvo["bottom"] + 1 and r["x0"] < direita and r["x1"] > alvo["x0"]
    ]
    fundo = min(abaixo, default=pagina.height)
    if fundo - alvo["bottom"] < 2:
        return ""
    recorte = pagina.crop((max(alvo["x0"] - 1, 0), alvo["bottom"] + 0.5, direita, fundo - 0.5))
    return recorte.extract_text() or ""


def ler(pdf: PDF, texto: str) -> dict[str, str]:
    """Campos do auto, em maiúsculas como os do legado (``data`` e os prazos ainda sem conversão)."""
    campos = dict.fromkeys(_CAMPOS, "")
    for pagina in pdf.pages:
        rotulos = pagina.search(_ROTULO, regex=True)
        # As colunas são as posições onde começam pelo menos dois rótulos (esquerda e direita).
        inicios = sorted({round(r["x0"]) for r in rotulos})
        colunas = [x for x in inicios if sum(abs(r["x0"] - x) < 3 for r in rotulos) >= 2]
        if not colunas:
            continue
        rotulos = [r for r in rotulos if any(abs(r["x0"] - x) < 3 for x in colunas)]
        # Cabeçalho de seção só na margem: "Lei 4253/85 - Art." no meio de um valor não conta.
        secoes = [s for s in pagina.search(_SECAO, regex=True) if s["x0"] < colunas[0] + 5]
        for campo, nome in _CAMPOS.items():
            if campos[campo]:
                continue
            alvo = next((r for r in rotulos if nome.fullmatch(r["text"].strip())), None)
            if alvo is None:
                continue
            valor = _recorte(pagina, alvo, rotulos, secoes)
            if campo == "dispositivo_legal_transgredido":
                valor = _FIM_DISPOSITIVO.sub("", valor)
            campos[campo] = re.sub(r"\s+", " ", valor).strip(" ,").upper()
    if not campos["infracao"]:
        motivo = _MOTIVO_RO.search(texto)
        if motivo:
            campos["infracao"] = re.sub(r"\s+", " ", motivo.group(1)).strip().upper()
    return campos
