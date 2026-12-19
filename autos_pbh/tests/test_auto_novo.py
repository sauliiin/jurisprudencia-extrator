"""Auto do SIF novo: duas colunas, o valor recortado abaixo de cada rótulo."""

from __future__ import annotations

from datetime import date

import pytest
from pdf_sintetico import Pagina, montar_pdf

from autos_pbh import Formato, ler_auto

AUTUADO = "PADARIA BOA VISTA LTDA"
ESQ, DIR = 32, 309


def _auto_de_infracao(com_iptu: bool) -> bytes:
    pagina = Pagina()
    for x, topo, texto in [
        (259, 33, "AUTO DE INFRAÇÃO 20260000001AI"),
        (ESQ, 60, "01 - IDENTIFICAÇÃO DO AUTUADO"),
        (ESQ, 76, "NOME/RAZÃO SOCIAL:"),
        (DIR, 76, "CPF/CNPJ:"),
        (ESQ, 86, AUTUADO),
        (DIR, 86, "00.000.000/0001-00"),
        (ESQ, 103, "02 - DADOS DA VISTORIA"),
        (ESQ, 119, "DATA DA CONSTATAÇÃO:"),
        (DIR, 119, "DOCUMENTO DE ORIGEM:"),
        (ESQ, 129, "10/09/2026 13:59"),
        (DIR, 129, "20260000002"),
        (ESQ, 145, "LOCAL DA CONSTATAÇÃO:"),
        (ESQ, 155, "RUA DAS FLORES, 10, Centro, Belo Horizonte/MG"),
        (ESQ, 172, "03 - TERMOS DA INFRAÇÃO COMETIDA"),
        (ESQ, 189, "DESCRIÇÃO DA INFRAÇÃO:"),
        (DIR, 189, "DETALHAMENTO RELACIONADO:"),
        (ESQ, 199, "Instalar engenho de publicidade em"),
        (DIR, 199, "Detalhamento único."),
        (ESQ, 208, "propriedade sem licença."),
        (ESQ, 223, "DESCRIÇÃO COMPLEMENTAR:"),
        (ESQ, 233, "CONSTATADO NO LOCAL."),
        (ESQ, 248, "DISPOSITIVO LEGAL TRANSGREDIDO:"),
        (DIR, 248, "PRAZO PARA DEFESA CONTRA ESTE DOCUMENTO:"),
        (ESQ, 258, "Lei 4253/85 - Art. 4º, Decreto 16529/16,"),
        (DIR, 258, "15 dias"),
        (ESQ, 267, "Art. 37, caput, I"),
        (ESQ, 280, "04 - PENALIDADE IMPOSTA"),
        (ESQ, 292, "VALOR DA MULTA (R$):"),
        (DIR, 292, "GRADAÇÃO:"),
        (ESQ, 302, "R$ 2.973,96"),
        (DIR, 302, "Leve"),
    ]:
        pagina.texto(x, topo, texto)
    if com_iptu:
        pagina.texto(DIR, 145, "ÍNDICE CADASTRAL (Nº IPTU):").texto(DIR, 155, "000000 000 0000")
    return montar_pdf(pagina)


@pytest.mark.parametrize("com_iptu", [True, False])
def test_auto_de_infracao_por_coluna(com_iptu: bool) -> None:
    auto = ler_auto(_auto_de_infracao(com_iptu))

    assert auto.formato is Formato.NOVO
    assert auto.numero_auto == "20260000001AI"
    assert auto.autuado == AUTUADO
    assert auto.infracao == "INSTALAR ENGENHO DE PUBLICIDADE EM PROPRIEDADE SEM LICENÇA."
    # a coluna da direita (o índice cadastral, quando há) não entra no endereço
    assert auto.local_constatacao == "RUA DAS FLORES, 10, CENTRO, BELO HORIZONTE/MG"
    # "85 - Art." no meio do valor não é cabeçalho de seção; a coluna da direita (prazo) não entra
    assert auto.dispositivo_legal_transgredido == "LEI 4253/85 - ART. 4º, DECRETO 16529/16, ART. 37, CAPUT, I"
    assert auto.lei == "LEI 4253/85"
    assert auto.data_lavratura == date(2026, 9, 10)
    assert auto.prazo_defesa_dias == 15
    # auto de infração não tem prazo para cumprimento
    assert auto.prazo_cumprimento_dias is None


@pytest.mark.parametrize(("impresso", "dias"), [("Imediato", 0), ("30 dias", 30)])
def test_auto_de_notificacao_com_prazo_para_cumprimento(impresso: str, dias: int) -> None:
    # Layout do AN do SIF novo: exigências à direita do dispositivo; os dois prazos lado a lado.
    pagina = Pagina()
    for x, topo, texto in [
        (259, 33, "AUTO DE NOTIFICAÇÃO 20260000001AN"),
        (ESQ, 60, "01 - IDENTIFICAÇÃO DO AUTUADO"),
        (ESQ, 76, "NOME/RAZÃO SOCIAL:"),
        (DIR, 76, "CPF/CNPJ:"),
        (ESQ, 86, AUTUADO),
        (DIR, 86, "00.000.000/0001-00"),
        (ESQ, 103, "02 - DADOS DA VISTORIA"),
        (ESQ, 119, "DATA DA CONSTATAÇÃO:"),
        (DIR, 119, "DOCUMENTO DE ORIGEM:"),
        (ESQ, 129, "16/09/2026 10:00"),
        (DIR, 129, "20260000002"),
        (ESQ, 172, "03 - TERMOS DA NOTIFICAÇÃO"),
        (ESQ, 189, "DESCRIÇÃO DA INFRAÇÃO:"),
        (DIR, 189, "DETALHAMENTO RELACIONADO:"),
        (ESQ, 199, "Utilizar passeio como estacionamento de veículo."),
        (DIR, 199, "Detalhamento único."),
        (ESQ, 248, "DISPOSITIVO LEGAL TRANSGREDIDO:"),
        (DIR, 248, "PELO PRESENTE FICA O NOTIFICADO OBRIGADO A SEGUIR AS SEGUINTES EXIGÊNCIAS:"),
        (ESQ, 258, "Lei 8616/03 - Arts. 15, caput e 19"),
        (DIR, 258, "Deixar de utilizar o passeio como estacionamento."),
        (ESQ, 282, "PRAZO PARA CUMPRIMENTO DAS EXIGÊNCIAS:"),
        (DIR, 282, "PRAZO PARA DEFESA CONTRA ESTE DOCUMENTO:"),
        (ESQ, 292, impresso),
        (DIR, 292, "45 dias"),
        (ESQ, 310, "04 - PENALIDADES A QUE ESTARÁ SUJEITO PELO NÃO CUMPRIMENTO DESTA NOTIFICAÇÃO"),
    ]:
        pagina.texto(x, topo, texto)
    auto = ler_auto(montar_pdf(pagina))

    assert auto.numero_auto == "20260000001AN"
    assert auto.dispositivo_legal_transgredido == "LEI 8616/03 - ARTS. 15, CAPUT E 19"
    assert auto.prazo_defesa_dias == 45
    assert auto.prazo_cumprimento_dias == dias


def test_auto_de_interdicao_sem_o_paragrafo_abaixo_do_dispositivo() -> None:
    pagina = Pagina()
    for x, topo, texto in [
        (259, 33, "AUTO DE INTERDIÇÃO 20260000001AT"),
        (ESQ, 76, "NOME/RAZÃO SOCIAL:"),
        (DIR, 76, "CPF/CNPJ:"),
        (ESQ, 86, AUTUADO),
        (ESQ, 103, "02 - TERMOS DA INFRAÇÃO COMETIDA"),
        (ESQ, 119, "LOCAL DA CONSTATAÇÃO:"),
        (ESQ, 129, "AVENIDA BRASIL, 100, Centro, Belo Horizonte/MG"),
        (ESQ, 145, "ATO OU FATO CONSTITUTIVO DA INTERDIÇÃO:"),
        (ESQ, 155, "Exercer atividade sem possibilidade de regularização."),
        (ESQ, 172, "DISPOSITIVO LEGAL TRANSGREDIDO:"),
        (ESQ, 182, "Lei 8616/03 - Art. 317, III"),
        (ESQ, 192, "Pelo presente, o autuado fica obrigado a manter a atividade interditada."),
        (ESQ, 208, "TIPO DE INTERDIÇÃO:"),
        (ESQ, 218, "Parcial"),
    ]:
        pagina.texto(x, topo, texto)

    auto = ler_auto(montar_pdf(pagina))

    assert auto.infracao == "EXERCER ATIVIDADE SEM POSSIBILIDADE DE REGULARIZAÇÃO."
    assert auto.dispositivo_legal_transgredido == "LEI 8616/03 - ART. 317, III"
    assert auto.lei == "LEI 8616/03"


def test_relatorio_de_orientacao_usa_o_motivo_da_vistoria() -> None:
    pagina = Pagina()
    for x, topo, texto in [
        (259, 33, "RELATÓRIO DE ORIENTAÇÃO 20260000001RO"),
        (ESQ, 60, "01 - IDENTIFICAÇÃO DO FISCALIZADO"),
        (ESQ, 76, "NOME/RAZÃO SOCIAL:"),
        (DIR, 76, "NOME FANTASIA:"),
        (ESQ, 86, AUTUADO),
        (ESQ, 103, "02 - DADOS DA VISTORIA"),
        (ESQ, 119, "DATA DA VISTORIA:"),
        (DIR, 119, "DOCUMENTO DE ORIGEM:"),
        (ESQ, 129, "02/09/2026 10:30"),
        (ESQ, 145, "LOCAL DE EXECUÇÃO:"),
        (DIR, 145, "ÍNDICE CADASTRAL (Nº IPTU):"),
        (ESQ, 155, "RUA DAS FLORES, 10, Centro, Belo Horizonte/MG"),
        (ESQ, 172, "03 - MOTIVO DA VISTORIA"),
        (ESQ, 182, "ORIENTAÇÃO SOBRE POLUIÇÃO SONORA"),
        (ESQ, 198, "04 - ORIENTAÇÕES"),
        (ESQ, 208, "ADEQUAR O ISOLAMENTO ACÚSTICO"),
    ]:
        pagina.texto(x, topo, texto)

    auto = ler_auto(montar_pdf(pagina))

    assert auto.autuado == AUTUADO
    assert auto.local_constatacao == "RUA DAS FLORES, 10, CENTRO, BELO HORIZONTE/MG"
    assert auto.infracao == "ORIENTAÇÃO SOBRE POLUIÇÃO SONORA"
    assert auto.data_lavratura == date(2026, 9, 2)
    # o relatório de orientação não tem dispositivo nem prazo de defesa
    assert (auto.dispositivo_legal_transgredido, auto.lei, auto.prazo_defesa_dias) == ("", "", None)
