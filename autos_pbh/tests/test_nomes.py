"""Ocultação de nomes sem diferenciar caixa, acento e pontuação."""

from __future__ import annotations

import re

from autos_pbh import MARCADOR, ocultar_nomes, padrao_nome


def test_nome_oculto_com_ou_sem_acento_e_caixa() -> None:
    texto = "Vistoria feita por Joana Pereira Lima; JOANA PEREIRA LIMA assinou."

    assert ocultar_nomes(texto, ["JOANA PEREIRA LIMA"]) == f"Vistoria feita por {MARCADOR}; {MARCADOR} assinou."
    assert ocultar_nomes("Fiscal: Joana Pereira Lima", ["JOANA PEREIRA LIMA"]) == f"Fiscal: {MARCADOR}"


def test_nome_mais_longo_primeiro() -> None:
    texto = "João da Silva Júnior e João da Silva"

    assert ocultar_nomes(texto, ["JOAO DA SILVA", "JOAO DA SILVA JUNIOR"], "[X]") == "[X] e [X]"


def test_nome_parcial_e_nome_curto_ficam() -> None:
    texto = "A fiscal Joana constatou; Ana viu."

    assert ocultar_nomes(texto, ["JOANA PEREIRA LIMA", "ANA", " "]) == texto
    assert ocultar_nomes(texto, []) == texto


def test_padrao_aceita_qualquer_pontuacao_entre_as_palavras() -> None:
    padrao = re.compile(padrao_nome("COMERCIO S/A"), re.IGNORECASE)

    assert padrao.search("Comércio S.A.")
    assert not padrao.search("COMERCIOS/A")
    assert re.search(padrao_nome("INFRA-ESTRUTURA"), "INFRAESTRUTURA")
