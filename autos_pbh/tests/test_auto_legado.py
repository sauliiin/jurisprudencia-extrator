"""Auto do SIF legado: campos lidos das células da tabela e, no que faltar, do texto corrido."""

from __future__ import annotations

from datetime import date

from pdf_sintetico import Pagina, montar_pdf

from autos_pbh import Formato, ler_auto
from autos_pbh.legado import campos_do_texto

AUTUADO = "PADARIA BOA VISTA LTDA"
ESQ, MEIO, DIR = 32.0, 360.0, 563.0


def _auto_legado(data_de_vistoria: str = "29/04/2026 12:10") -> bytes:
    pagina = (
        Pagina()
        .celula(ESQ, 30, MEIO, 60, "AUTO DE NOTIFICAÇÃO", "DATA IMPRESSÃO: HORA IMPRESSÃO:", "29/04/2026 13:30")
        .celula(MEIO, 30, DIR, 60, "Nº:", "20260000001AN")
        .celula(ESQ, 60, DIR, 90, "NOME (RAZÃO SOCIAL OU PESSOA FÍSICA):", AUTUADO)
        .celula(ESQ, 90, DIR, 120, "ATO OU FATO CONSTITUTIVO DA INFRAÇÃO:", "DEIXAR DE ROÇAR O LOTE VAGO.")
        .celula(ESQ, 120, MEIO, 150, "DISPOSITIVO LEGAL TRANSGREDIDO:", "LEI 9725/09 - ART. 40, DECRETO 13842/10")
        .celula(MEIO, 120, DIR, 150, "DATA DE VISTORIA :", data_de_vistoria)
        .celula(ESQ, 150, MEIO, 190, "PRAZO PARA CUMPRIMENTO", "DAS EXIGÊNCIAS:", "30 DIA(S)")
        .celula(MEIO, 150, DIR, 190, "PRAZO PARA RECURSO", "CONTRA ESTE", "DOCUMENTO:", "45 DIA(S)")
        .celula(ESQ, 190, MEIO, 220, "LOCAL DA CONSTATAÇÃO DA INFRAÇÃO (ENDEREÇO COMPLETO):", "RUA DAS FLORES, Nº 10")
        .celula(MEIO, 190, DIR, 220, "BAIRRO:", "CENTRO")
    )
    return montar_pdf(pagina)


def test_campos_das_celulas_da_tabela() -> None:
    auto = ler_auto(_auto_legado())

    assert auto.formato is Formato.LEGADO
    assert auto.reconhecido
    assert auto.numero_auto == "20260000001AN"
    assert auto.autuado == AUTUADO
    assert auto.infracao == "DEIXAR DE ROÇAR O LOTE VAGO."
    assert auto.dispositivo_legal_transgredido == "LEI 9725/09 - ART. 40, DECRETO 13842/10"
    assert auto.lei == "LEI 9725/09"
    # o bairro fica numa célula à parte e entra no endereço
    assert auto.local_constatacao == "RUA DAS FLORES, Nº 10 - CENTRO"
    assert auto.data_lavratura == date(2026, 4, 29)
    # o prazo de defesa, e não o de cumprimento das exigências
    assert auto.prazo_defesa_dias == 45
    assert auto.prazo_cumprimento_dias == 30


def test_data_de_vistoria_por_extenso() -> None:
    auto = ler_auto(_auto_legado(data_de_vistoria="7 DE AGO. DE 2025 09:20"))

    assert auto.data_lavratura == date(2025, 8, 7)


def test_campos_lidos_do_texto_corrido() -> None:
    texto = (
        f"NOME (RAZÃO SOCIAL OU PESSOA FÍSICA): {AUTUADO}\n"
        "NOME FANTASIA: PADARIA\n"
        "ATO OU FATO CONSTITUTIVO DA INFRAÇÃO: DEIXAR DE ROÇAR O LOTE\n"
        "DESCRIÇÃO COMPLEMENTAR: mato alto\n"
        "DISPOSITIVO LEGAL TRANSGREDIDO: DATA DE VISTORIA :\n"
        "LEI 8616/03 - ART. 12 01/02/2025 10:00\n"
        "LOCAL DA CONSTATAÇÃO DA INFRAÇÃO (ENDEREÇO COMPLETO): RUA A, 10\n"
        "PENALIDADE: MULTA\n"
    )

    campos = campos_do_texto(texto)

    assert campos["autuado"] == AUTUADO
    assert campos["infracao"] == "DEIXAR DE ROÇAR O LOTE"
    assert campos["local_constatacao"] == "RUA A, 10"
    assert "01/02/2025" in campos["data"]
