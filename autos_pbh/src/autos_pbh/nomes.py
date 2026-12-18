"""Busca de nomes sem diferenciar caixa, acento e pontuação, e ocultação desses nomes."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

MARCADOR = "XXXXXX"
# Nomes mais curtos que isso casariam com palavras comuns do texto.
NOME_MIN_CARACTERES = 5


def _sem_acento(ch: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c)).casefold()


# O SIF grava os nomes sem acento ("PARTICIPACOES") e o texto às vezes os traz com acento
# ("PARTICIPAÇÕES"): cada letra casa com as variantes acentuadas dela.
_VARIANTES_LETRA: dict[str, str] = {}
for _codigo in range(0x41, 0x250):
    _ch = chr(_codigo)
    if _ch.isalpha() and len(_sem_acento(_ch)) == 1:
        _VARIANTES_LETRA[_sem_acento(_ch)] = _VARIANTES_LETRA.get(_sem_acento(_ch), "") + _ch


def padrao_nome(nome: str) -> str:
    """Regex (para usar com ``re.IGNORECASE``) que acha o nome inteiro, com ou sem acento.

    Entre as palavras, aceita qualquer pontuação: "S/A" casa com "S.A." e "LTDA. - EPP" com
    "LTDA - EPP". Onde o nome tem espaço, exige ao menos um separador; onde tem só pontuação
    ("INFRA-ESTRUTURA"), aceita também as palavras coladas.
    """

    def letra(ch: str) -> str:
        variantes = _VARIANTES_LETRA.get(_sem_acento(ch)) if ch.isalpha() else None
        return f"[{re.escape(variantes)}]" if variantes else re.escape(ch)

    partes = re.split(r"([\W_]+)", nome.strip())
    padrao = ""
    for i, parte in enumerate(partes):
        if i % 2 == 0:
            padrao += "".join(letra(ch) for ch in parte)
        elif partes[i - 1] and partes[i + 1]:
            padrao += r"[\W_]+" if re.search(r"\s", parte) else r"[\W_]*"
    return r"(?<!\w)" + padrao + r"(?!\w)"


def ocultar_nomes(texto: str, nomes: Iterable[str], marcador: str = MARCADOR) -> str:
    """Troca cada nome completo do texto pelo marcador.

    Só o nome inteiro é trocado: "Marco Túlio Dias Reis" some, mas "Marco Túlio" sozinho fica.
    Os nomes parciais são encontrados pela revisão do relator.
    """
    variantes = {" ".join(nome.split()) for nome in nomes}
    variantes = {nome for nome in variantes if len(nome) >= NOME_MIN_CARACTERES}
    if not variantes:
        return texto
    # Mais longo primeiro: "JOÃO DA SILVA JÚNIOR" antes de "JOÃO DA SILVA".
    ordem = sorted(variantes, key=len, reverse=True)
    padrao = re.compile("|".join(padrao_nome(nome) for nome in ordem), re.IGNORECASE)
    return padrao.sub(marcador, texto)
