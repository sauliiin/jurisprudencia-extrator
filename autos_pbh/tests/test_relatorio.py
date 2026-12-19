"""Relatório de vistoria: considerações sem cabeçalho e rodapé, nomes para ocultar e autos lavrados."""

from __future__ import annotations

import pytest
from pdf_sintetico import Pagina, montar_pdf

from autos_pbh import MARCADOR, PdfInvalido, RelatorioVistoria, ler_relatorio_vistoria, ocultar_nomes
from autos_pbh.relatorio import PAGINAS_MAX

FISCAL = "JOANA PEREIRA LIMA"
OUTRO_FISCAL = "PAULO MENDES ROCHA"
CONTATO = "Carlos Antunes"


def _pagina(numero: int, total: int) -> Pagina:
    """Página com o cabeçalho e o bloco de assinatura que o relatório repete em todas."""
    return (
        Pagina()
        .texto(83, 33, "PREFEITURA DE")
        .texto(242, 41, f"RELATÓRIO DE VISTORIA 01/10/2026 {numero}/{total}")
        .texto(78, 49, "BELO HORIZONTE")
        .texto(44, 70, "AGENDA: DEMANDA: DATA AGENDADA: PERÍODO DA VISTORIA:")
        .texto(44, 80, "100000 20260000009 10/09/2026 10/09/2026 14:30:00")
        .texto(44, 100, "PROCESSO ADMINISTRATIVO: TIPO: NÚMERO:")
        .texto(44, 108, "- Ficha de Vistoria 1000000 Placa do Veículo (AN ou AI):")
        .texto(48, 779, "BM - NOME DO FISCAL:")
        .texto(310, 779, "BM - NOME DO FISCAL:")
        .texto(48, 787, f"012345-6 - {FISCAL}")
        .texto(310, 787, f"065432-1 - {OUTRO_FISCAL}")
    )


def _relatorio() -> bytes:
    primeira = (
        _pagina(1, 2)
        .texto(44, 140, "Contato:")
        .texto(310, 140, "CPF:")
        .texto(44, 150, CONTATO)
        .texto(310, 150, "00000000000")
        .linhas(73, 180, "O LOTE POSSUI FECHAMENTO NO ALINHAMENTO ?", "RESPOSTA: Não")
        .texto(44, 400, "Documentos Fiscais lavrados")
        .texto(44, 412, "20260000001AI Deixar de roçar terreno não edificado. 10/09/2026 15:00")
        .texto(44, 600, "Considerações Fiscais")
        .linhas(
            44,
            615,
            "Em vistoria realizada pela fiscal Joana Pereira Lima, constatou-se o lote",
            "sem capina e com entulho.",
        )
        .linhas(44, 650, "Lavrado o auto de infração.", "Solicita-se o envio do auto ao")
    )
    segunda = (
        _pagina(2, 2)
        .texto(44, 130, "proprietário e a publicação no DOM.")
        .texto(44, 200, "Registro Fotográfico")
        .texto(44, 212, "Foto 1 - frente do lote")
    )
    return montar_pdf(primeira, segunda)


def test_consideracoes_sem_cabecalho_nem_rodape_e_com_paragrafos() -> None:
    relatorio = ler_relatorio_vistoria(_relatorio())

    assert relatorio.reconhecido
    assert relatorio.consideracoes_fiscais == (
        "Em vistoria realizada pela fiscal Joana Pereira Lima, constatou-se o lote sem capina e com entulho."
        "\n\n"
        # o parágrafo continua na página seguinte, depois do cabeçalho repetido
        "Lavrado o auto de infração. Solicita-se o envio do auto ao proprietário e a publicação no DOM."
    )


def test_nomes_para_ocultar_e_autos_lavrados() -> None:
    relatorio = ler_relatorio_vistoria(_relatorio())

    # cada página repete as assinaturas; os nomes voltam uma vez só, sem a matrícula
    assert relatorio.nomes_fiscais == (FISCAL, OUTRO_FISCAL)
    assert relatorio.fiscal_responsavel == FISCAL
    # o CPF da coluna ao lado não entra
    assert relatorio.nome_contato == CONTATO
    assert relatorio.autos_lavrados == ("20260000001AI",)

    consideracoes = ocultar_nomes(relatorio.consideracoes_fiscais, relatorio.nomes_fiscais)
    assert f"pela fiscal {MARCADOR}," in consideracoes
    assert "Joana" not in consideracoes


def test_relatorio_sem_consideracoes() -> None:
    pagina = _pagina(1, 1).texto(44, 140, "Documentos Fiscais lavrados")

    relatorio = ler_relatorio_vistoria(montar_pdf(pagina))

    assert relatorio.reconhecido
    assert relatorio.consideracoes_fiscais == ""
    assert relatorio.nome_contato == ""


def test_documento_que_nao_e_relatorio() -> None:
    auto = Pagina().texto(259, 33, "AUTO DE INFRAÇÃO 20260000001AI")

    assert ler_relatorio_vistoria(montar_pdf(auto)) == RelatorioVistoria(reconhecido=False)


def test_relatorio_com_paginas_demais() -> None:
    with pytest.raises(PdfInvalido, match=f"limite é {PAGINAS_MAX}"):
        ler_relatorio_vistoria(montar_pdf(*[_pagina(1, 1) for _ in range(PAGINAS_MAX + 1)]))


@pytest.mark.parametrize(
    "assinatura",
    [f"117468-X - {FISCAL}", FISCAL, f"012345-6 - {FISCAL}"],
    ids=["matricula-com-X", "so-o-nome", "matricula-com-digito"],
)
def test_fiscal_do_legado_so_o_nome(assinatura: str) -> None:
    """No legado o fiscal vem com ou sem a matrícula, repetido nas duas vias."""
    pagina = (
        Pagina()
        .texto(242, 41, "RELATÓRIO DE VISTORIA 01/10/2026 1/1")
        .texto(44, 108, "- Ficha de Vistoria 1000000 Placa do Veículo (AN ou AI):")
        .texto(44, 600, "Considerações Fiscais")
        .texto(44, 615, "Constatou-se o passeio irregular.")
        .texto(48, 779, "BM - NOME DO FISCAL:")
        .texto(310, 779, "BM - NOME DO FISCAL:")
        .texto(48, 787, assinatura)
        .texto(310, 787, assinatura)
        .texto(48, 797, "_" * 40)
    )

    relatorio = ler_relatorio_vistoria(montar_pdf(pagina))

    assert relatorio.fiscal_responsavel == FISCAL
    assert relatorio.nomes_fiscais == (FISCAL,)
    assert relatorio.consideracoes_fiscais == "Constatou-se o passeio irregular."


# ---------- SIF novo ----------


def _pagina_nova(numero: int, total: int) -> Pagina:
    """O título no alto e a data de impressão no pé, repetidos em toda página."""
    return (
        Pagina()
        .texto(248, 33, "RELATÓRIO DE VISTORIA")
        .texto(38, 800, f"DATA E HORA DA IMPRESSÃO: 19/12/2026 12:08 {numero} / {total}")
    )


def _relatorio_novo(consideracoes: tuple[str, ...]) -> bytes:
    primeira = (
        _pagina_nova(1, 2)
        .texto(31, 60, "01 — DADOS DA DEMANDA / EXPEDIENTE")
        .texto(31, 75, "CÓDIGO DA DEMANDA / EXPEDIENTE")
        .texto(31, 85, "20260000009")
        .texto(31, 400, "06 — VISTORIA DE CAMPO")
        .texto(31, 420, "EQUIPE DE VISTORIA")
        .texto(31, 440, "FISCAL RESPONSÁVEL PELO ATENDIMENTO")
        .texto(309, 440, "LOCAL DE TRABALHO / LOTAÇÃO")
        .texto(31, 450, FISCAL)
        .texto(309, 450, "GERÊNCIA DE FISCALIZAÇÃO")
        .texto(31, 470, "CARGO / FUNÇÃO")
        .texto(31, 480, "FISCAL DE ATIVIDADES URBANAS")
        .texto(31, 600, "07 — AUTOS")
        .texto(33, 620, "1 20260000001AT EMPRESA FICTÍCIA LTDA 26/10/2026")
        .texto(31, 700, "08 — CONSIDERAÇÕES FISCAIS")
        .linhas(31, 716, *consideracoes[:2])
    )
    segunda = _pagina_nova(2, 2).linhas(31, 60, *consideracoes[2:]).texto(31, 120, "09 — ANEXOS")
    return montar_pdf(primeira, segunda)


def test_relatorio_do_sif_novo() -> None:
    relatorio = ler_relatorio_vistoria(
        _relatorio_novo(
            (
                "Em atendimento à demanda, a fiscalização compareceu ao local e constatou",
                "a atividade sem alvará de localização.",
                "Foi lavrado o auto de infração nº 20260000001AT.",
            )
        )
    )

    assert relatorio.reconhecido
    assert relatorio.fiscal_responsavel == FISCAL
    assert relatorio.nomes_fiscais == (FISCAL,)
    # o texto passa para a página seguinte, sem o título nem a data de impressão
    assert relatorio.consideracoes_fiscais == (
        "Em atendimento à demanda, a fiscalização compareceu ao local e constatou a atividade sem alvará de "
        "localização. Foi lavrado o auto de infração nº 20260000001AT."
    )
    assert relatorio.autos_lavrados == ("20260000001AT",)


def test_relatorio_do_sif_novo_sem_consideracoes() -> None:
    relatorio = ler_relatorio_vistoria(
        _relatorio_novo(("Não existe registro de consideração fiscal associado ao processo de vistoria.",))
    )

    assert relatorio.reconhecido
    assert relatorio.consideracoes_fiscais == ""
    assert relatorio.fiscal_responsavel == FISCAL
