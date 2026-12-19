"""Normalização dos valores lidos: rótulos, datas, prazos, número do auto e lei."""

from __future__ import annotations

import re
import unicodedata
from datetime import date

# Ano com quatro dígitos, sete dígitos de sequência e o tipo: 20260101011AI, 20220009623AN.
NUMERO_AUTO = re.compile(r"\b(?:19|20)\d{9}[A-Z]{2}\b")
# "10/11/2026" ou, em alguns autos do legado, "7 DE AGO. DE 2025".
_DATA = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b|\b(\d{1,2}) DE ([A-ZÇ]{3})[A-ZÇ]*\.? DE (\d{4})\b", re.IGNORECASE)
_MESES = ("JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ")
_DIAS = re.compile(r"\b(\d{1,3})\s*DIA", re.IGNORECASE)
_LEI = re.compile(r"\bLEI\s+\d+[\./]\d+\b", re.IGNORECASE)


def rotulo_normalizado(valor: str) -> str:
    """Rótulo sem acento, sem caixa e sem pontuação, para comparar "DATA DE VISTORIA :" e afins."""
    valor = unicodedata.normalize("NFKD", valor)
    valor = "".join(ch for ch in valor if not unicodedata.combining(ch)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", valor).strip()


def limpar_valor(valor: str) -> str:
    """Junta os espaços e desfaz o valor repetido que algumas células do legado trazem ("X Y X Y")."""
    valor = re.sub(r"\s+", " ", valor or "").strip(" :-")
    palavras = valor.split()
    if len(palavras) >= 2 and len(palavras) % 2 == 0:
        metade = len(palavras) // 2
        if palavras[:metade] == palavras[metade:]:
            valor = " ".join(palavras[:metade])
    return valor


def primeira_lei(dispositivo: str) -> str:
    """Primeira lei citada no dispositivo legal: "LEI 9725/09 - ART. 40, DECRETO ..." → "LEI 9725/09"."""
    achado = _LEI.search(dispositivo or "")
    return re.sub(r"\s+", " ", achado.group(0).upper()).strip() if achado else ""


def ler_data(texto: str) -> date | None:
    """Primeira data válida do texto, em dd/mm/aaaa ou por extenso com o mês abreviado."""
    for achado in _DATA.finditer(texto or ""):
        dia, mes, ano, dia_ext, mes_ext, ano_ext = achado.groups()
        if dia_ext:
            nome_do_mes = mes_ext.upper()
            if nome_do_mes not in _MESES:
                continue
            dia, mes, ano = dia_ext, str(_MESES.index(nome_do_mes) + 1), ano_ext
        try:
            return date(int(ano), int(mes), int(dia))
        except ValueError:
            continue
    return None


def ler_dias(texto: str) -> int | None:
    """Prazo em dias: "15 dias", "1 dia", "30 DIA(S)"."""
    achado = _DIAS.search(texto or "")
    return int(achado.group(1)) if achado else None


def ler_prazo_cumprimento(texto: str) -> int | None:
    """Prazo para cumprimento das exigências: "30 DIA(S)", "15 dias" ou "Imediato" (0 dia)."""
    if re.search(r"\bIMEDIAT", texto or "", re.IGNORECASE):
        return 0
    return ler_dias(texto)


def numero_do_auto(texto: str) -> str:
    """Primeiro número de auto do texto; no cabeçalho do PDF, é o do próprio auto."""
    achado = NUMERO_AUTO.search(texto or "")
    return achado.group(0) if achado else ""
