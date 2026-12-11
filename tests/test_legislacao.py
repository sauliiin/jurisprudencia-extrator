"""Legislação: texto com a redação revogada marcada, nome da norma e divisão em artigos."""

import pytest

from legislacao import dividir, html_para_texto, norma_do_nome, sem_fora_do_bmp


def _trechos(texto: str, riscado: list[list[int]]) -> list[str]:
    return [texto[a:b] for a, b in riscado]


def test_paragrafos_viram_linhas_e_o_riscado_e_marcado():
    html = (
        "<html><head><title>Lei</title><style>p{}</style></head><body>"
        "<p>Art. 1º - Texto vigente.</p>"
        "<p><strike>Art. 2º - Redação antiga.</strike></p>"
        "<p>Art. 2º - Redação nova.</p>"
        "</body></html>"
    )
    texto, riscado = html_para_texto(html)

    # As quebras do último parágrafo ficam no fim; dividir() as tira de cada unidade.
    assert texto.rstrip() == "Art. 1º - Texto vigente.\n\nArt. 2º - Redação antiga.\n\nArt. 2º - Redação nova."
    assert _trechos(texto, riscado) == ["Art. 2º - Redação antiga."]


def test_risco_por_estilo_e_paragrafos_riscados_seguidos_viram_um_trecho():
    html = (
        '<p><span style="text-decoration: line-through">Primeiro revogado.</span></p>'
        "<p><s>Segundo revogado.</s></p>"
        "<p>Vigente.</p>"
    )
    texto, riscado = html_para_texto(html)

    assert _trechos(texto, riscado) == ["Primeiro revogado.\n\nSegundo revogado."]
    assert texto.rstrip().endswith("Vigente.")


def test_linha_de_tabela_vira_celulas_separadas_por_barra():
    html = "<table><tr><td>96</td><td> Utilizar mesas </td><td></td><td>R$ 500</td></tr></table><p>Fim</p>"
    texto, riscado = html_para_texto(html)

    assert texto.rstrip() == "96 | Utilizar mesas | R$ 500\n\nFim"
    assert riscado == []


def test_caracteres_fora_do_plano_basico_saem_para_as_posicoes_valerem_no_navegador():
    assert sem_fora_do_bmp("﻿Art. 1º 🙂 texto") == "Art. 1º  texto"
    texto, riscado = html_para_texto("<p>﻿🙂<s>Revogado</s></p>")
    assert _trechos(texto, riscado) == ["Revogado"]


@pytest.mark.parametrize(
    ("nome", "norma"),
    [
        ("lei10534_Anexo II - Cap.VII.xls", "Lei 10.534"),
        ("lei-10534 -Anexo I.docx", "Lei 10.534"),
        ("dec16529-anexo-I.pdf", "Decreto 16.529"),
        ("Lei 8616-atual.doc", "Lei 8.616"),
        ("Parecer sobre toldos.pdf", None),
    ],
)
def test_norma_vem_do_nome_do_arquivo(nome, norma):
    assert norma_do_nome(nome) == norma


TEXTO_LEI = """LEI Nº 9.999

Dispõe sobre posturas.

CAPÍTULO I
DAS DISPOSIÇÕES GERAIS

Art. 1º - Esta lei trata das posturas.

Art. 2º - Redação antiga do artigo.

Art. 2º - Redação nova do artigo.

Seção I
Dos Toldos

Art. 3º A - Toldo depende de licença.

Art. 17 revogado pelo Decreto 1.000.

CAPÍTULO II – DAS PENALIDADES

Art. 18 - Multa."""


def test_divide_em_preambulo_e_artigos_com_capitulo_e_secao():
    unidades = dividir(TEXTO_LEI, "lei9999-atual.doc")

    assert [u["id"] for u in unidades] == ["preambulo", "art-1", "art-2", "art-2-2", "art-3-A", "art-17", "art-18"]
    assert [u["rotulo"] for u in unidades][:2] == ["Ementa e preâmbulo", "Art. 1º"]
    por_id = {u["id"]: u for u in unidades}
    assert por_id["art-3-A"]["rotulo"] == "Art. 3º-A"
    assert por_id["art-1"]["contexto"] == "CAPÍTULO I – DAS DISPOSIÇÕES GERAIS"
    assert por_id["art-3-A"]["contexto"] == "CAPÍTULO I – DAS DISPOSIÇÕES GERAIS · Seção I – Dos Toldos"
    assert por_id["art-18"]["contexto"] == "CAPÍTULO II – DAS PENALIDADES"
    # O título do capítulo seguinte não fica no fim do artigo anterior.
    assert TEXTO_LEI[por_id["art-17"]["inicio"] : por_id["art-17"]["fim"]] == "Art. 17 revogado pelo Decreto 1.000."
    assert por_id["preambulo"]["contexto"] == ""


def test_artigo_com_cabecalho_riscado_sai_como_revogado():
    inicio = TEXTO_LEI.index("Art. 2º - Redação antiga")
    fim = TEXTO_LEI.index("\n", inicio)
    unidades = dividir(TEXTO_LEI, "lei9999-atual.doc", riscado=[[inicio, fim]])

    revogados = [u["id"] for u in unidades if u["revogado"]]
    assert revogados == ["art-2-revogado"]
    assert "art-2" in [u["id"] for u in unidades]


def test_anexo_divide_por_item_da_tabela():
    texto = "Planilha 1: Tabela\n96 | Utilizar mesas | R$ 500\n97 | Expor mercadoria | R$ 300\n97A | Outro | R$ 100"
    unidades = dividir(texto, "lei10534_Anexo II - Cap.VII.xls")

    assert [u["id"] for u in unidades] == ["item-96", "item-97", "item-97A"]
    assert unidades[0]["rotulo"] == "Anexo II, item 96"
    # Uma aba só: o nome da planilha não entra no contexto.
    assert unidades[0]["contexto"] == ""


def test_documento_sem_artigos_fica_inteiro():
    unidades = dividir("Tabela de valores atualizada.", "lei1234 tabela.pdf")

    assert len(unidades) == 1
    assert unidades[0]["tipo"] == "documento"
    assert (unidades[0]["inicio"], unidades[0]["fim"]) == (0, len("Tabela de valores atualizada."))
