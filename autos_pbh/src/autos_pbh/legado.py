"""Auto do SIF legado: cada campo é uma célula de tabela, com o rótulo na primeira linha.

A leitura pelas tabelas é a principal; a leitura pelo texto corrido cobre as células que o
pdfplumber não reconhece como tabela.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from pdfplumber.pdf import PDF

from autos_pbh._texto import limpar_valor, rotulo_normalizado

CAMPOS = ("autuado", "infracao", "dispositivo_legal_transgredido", "local_constatacao")

_ROTULOS = {
    "autuado": "NOME RAZAO SOCIAL OU PESSOA FISICA",
    "infracao": "ATO OU FATO CONSTITUTIVO DA INFRACAO",
    "dispositivo_legal_transgredido": "DISPOSITIVO LEGAL TRANSGREDIDO",
    "local_constatacao": "LOCAL DA CONSTATACAO DA INFRACAO ENDERECO COMPLETO",
}
_ROTULO_DATA = "DATA DE VISTORIA"
_ROTULOS_PRAZO = ("PRAZO PARA RECURSO", "PRAZO PARA DEFESA")
_ROTULO_CUMPRIMENTO = "PRAZO PARA CUMPRIMENTO"
_DATA_NO_TEXTO = re.compile(r"DATA DE VISTORIA\s*:(.{0,200})", re.IGNORECASE | re.DOTALL)


def _valor_da_celula(celula: str, rotulo: str) -> str:
    linhas = [ln.strip() for ln in str(celula).splitlines() if ln.strip()]
    if not linhas or rotulo_normalizado(rotulo) not in rotulo_normalizado(linhas[0]):
        return ""
    if len(linhas) > 1:
        return limpar_valor(" ".join(linhas[1:]))
    if ":" in linhas[0]:
        return limpar_valor(linhas[0].split(":", 1)[1])
    return ""


def campos_das_tabelas(pdf: PDF) -> dict[str, str]:
    """Os quatro campos de texto, a data da vistoria e os prazos (defesa e cumprimento), lidos das células."""
    campos = dict.fromkeys((*CAMPOS, "data", "prazo", "cumprimento"), "")
    for pagina in pdf.pages:
        for tabela in pagina.extract_tables() or []:
            for linha in tabela or []:
                local = ""
                bairro = ""
                for celula in linha or []:
                    if not celula:
                        continue
                    for campo, rotulo in _ROTULOS.items():
                        if campos[campo]:
                            continue
                        valor = _valor_da_celula(celula, rotulo)
                        if valor and campo == "local_constatacao":
                            local = valor
                        elif valor:
                            campos[campo] = valor
                    if local and not bairro:
                        bairro = _valor_da_celula(celula, "BAIRRO")
                    campos["data"] = campos["data"] or _valor_da_celula(celula, _ROTULO_DATA)
                    for rotulo in _ROTULOS_PRAZO:
                        campos["prazo"] = campos["prazo"] or _valor_da_celula(celula, rotulo)
                    campos["cumprimento"] = campos["cumprimento"] or _valor_da_celula(celula, _ROTULO_CUMPRIMENTO)
                if local and not campos["local_constatacao"]:
                    com_bairro = bairro and bairro not in local
                    campos["local_constatacao"] = f"{local} - {bairro}" if com_bairro else local
    return campos


def _campo_do_texto(texto: str, rotulo: str, rotulos_seguintes: Iterable[str]) -> str:
    fim = "|".join(rotulos_seguintes)
    padrao = re.compile(
        rf"{rotulo}\s*:?\s*(.+?)(?=\n\s*(?:{fim})\s*:|\n\s*\d{{2}}\s+-|\Z)",
        re.IGNORECASE | re.DOTALL,
    )
    achado = padrao.search(texto)
    return limpar_valor(achado.group(1)) if achado else ""


def campos_do_texto(texto: str) -> dict[str, str]:
    """Os quatro campos de texto e a data da vistoria, lidos do texto corrido do PDF."""
    data = _DATA_NO_TEXTO.search(texto)
    return {
        "autuado": _campo_do_texto(
            texto,
            r"NOME\s*\(RAZ[ÃA]O\s+SOCIAL\s+OU\s+PESSOA\s+F[ÍI]SICA\)",
            ["NOME FANTASIA", "CNPJ/CPF", "CPF/CNPJ", "DML", "ATIVIDADE EXERCIDA"],
        ),
        "infracao": _campo_do_texto(
            texto,
            r"ATO\s+OU\s+FATO\s+CONSTITUTIVO\s+DA\s+INFRA[ÇC][ÃA]O",
            ["DESCRI[ÇC][ÃA]O COMPLEMENTAR", "DISPOSITIVO LEGAL TRANSGREDIDO"],
        ),
        "dispositivo_legal_transgredido": _campo_do_texto(
            texto,
            r"DISPOSITIVO\s+LEGAL\s+TRANSGREDIDO",
            [
                "DATA DE VISTORIA",
                "DADOS DO VE[ÍI]CULO",
                "PELO PRESENTE",
                "PRAZO PARA CUMPRIMENTO",
                "LOCAL DA CONSTATA[ÇC][ÃA]O",
            ],
        ),
        "local_constatacao": _campo_do_texto(
            texto,
            r"LOCAL\s+DA\s+CONSTATA[ÇC][ÃA]O\s+DA\s+INFRA[ÇC][ÃA]O\s*\(ENDERE[ÇC]O\s+COMPLETO\)",
            ["PENALIDADE", "VALOR BASE", "DETALHAMENTO DA MULTA", "NA REINCID[ÊE]NCIA"],
        ),
        # No texto corrido, a data vem depois do dispositivo legal, que divide a linha com ela.
        "data": data.group(1) if data else "",
    }


def ler(pdf: PDF, texto: str) -> dict[str, str]:
    """Campos do auto legado, em texto (``data`` e os prazos ainda sem conversão).

    As tabelas primeiro, o texto corrido no que faltar. Os prazos só são lidos da tabela: no texto
    corrido, o de defesa divide a linha com o de cumprimento e não dá para separar os dois.
    """
    campos = campos_das_tabelas(pdf)
    for campo, valor in campos_do_texto(texto).items():
        campos[campo] = campos[campo] or valor
    return campos
