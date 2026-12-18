"""Acervo público: autos reaproveitados, regra de descarte, máscara do autuado e o JSONL publicado."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import AUTO_FORA, AUTO_PASSEIO, FonteFalsa

import preparar_acervo_publico as pap

AUTUADO = "PADARIA BOA VISTA LTDA"


def _auto(numero: str, **campos: object) -> pap.AutoInfo:
    return pap.AutoInfo(numero=numero, idn=numero[:-2], tipo=numero[-2:], **campos)  # type: ignore[arg-type]


def _registro(file_id: str, autos: list[pap.AutoInfo], texto: str = "") -> pap.VotoRecord:
    return pap.VotoRecord(
        file_id=file_id,
        nome_arquivo=f"Voto - {AUTUADO}.pdf",
        instancia="1a_instancia",
        decisao_instancia="Decisão de 1ª instância",
        caminho_bruto="/home/alguem/votos_brutos/1a_instancia/voto.pdf",
        protocolo="31.00766504_2025-64",
        assunto=f"cancelamento do auto n° {AUTO_PASSEIO}",
        texto=texto,
        autos=autos,
    )


@pytest.fixture
def store(tmp_path: Path):
    indice = pap.IndexStore(tmp_path / "indice.db")
    yield indice
    indice.close()


# ---------- Máscara do autuado (LGPD) ----------


def test_autuado_mascarado_sem_diferenciar_caixa_acento_e_pontuacao() -> None:
    payload = {
        "nome_arquivo": "Voto - Padaria Boa Vista Ltda.pdf",
        "assunto": "Recurso de PADARIA BOA VISTA LTDA - ME",
        "texto": "Solicitante: Padaria Boa Vista Ltda. e João da Silva, sócio.",
        "autos": [
            {"autuado": AUTUADO, "infracao": "X", "local_constatacao": "RUA A, 10 - PADARIA BOA VISTA LTDA"},
            {"autuado": "JOAO DA SILVA 11122233344", "infracao": "Y", "local_constatacao": ""},
        ],
    }

    publico = pap._payload_publico(payload)

    assert all("autuado" not in auto for auto in publico["autos"])
    assert publico["nome_arquivo"] == "Voto - [AUTUADO].pdf"
    assert publico["assunto"] == "Recurso de [AUTUADO] - ME"
    # o SIF grava sem acento e com o CPF; o voto cita só o nome, com acento
    assert publico["texto"] == "Solicitante: [AUTUADO]. e [AUTUADO], sócio."
    assert publico["autos"][0]["local_constatacao"] == "RUA A, 10 - [AUTUADO]"


def test_jsonl_publicado_sem_autuado_e_sem_caminho_local(store: pap.IndexStore, tmp_path: Path) -> None:
    auto = _auto(AUTO_PASSEIO, autuado=AUTUADO, infracao="DEIXAR DE CONSTRUIR PASSEIO", pdf_encontrado=True)
    store.save_voto(_registro("v1", [auto], texto=f"A {AUTUADO} recorreu."))

    assert store.export_jsonl(tmp_path / "votos.jsonl") == 1
    linha = (tmp_path / "votos.jsonl").read_text(encoding="utf-8")
    registro = json.loads(linha)

    assert AUTUADO not in linha
    assert "caminho_bruto" not in registro
    assert "/home/" not in linha
    assert registro["texto"] == "A [AUTUADO] recorreu."
    assert registro["autos"][0]["infracao"] == "DEIXAR DE CONSTRUIR PASSEIO"


# ---------- Autos: o que já se sabe não é consultado de novo ----------


def test_auto_de_decisao_ja_indexada_e_reaproveitado(store: pap.IndexStore, fonte: FonteFalsa) -> None:
    store.save_voto(_registro("v1", [_auto(AUTO_PASSEIO, infracao="X", lei="LEI 8616/03", pdf_encontrado=True)]))
    # um "não achei" antigo no cache não esconde o que a decisão indexada já tem
    store.save_auto(_auto(AUTO_PASSEIO))

    info = pap.AutoClient(store, rate=1000, fonte=fonte).consultar_auto("20250000001", "AI")

    assert (info.infracao, info.lei, info.pdf_encontrado) == ("X", "LEI 8616/03", True)
    assert fonte.consultas == []


def test_auto_novo_vai_a_fonte_e_fica_guardado(
    store: pap.IndexStore, fonte: FonteFalsa, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pap, "_parse_auto_pdf", lambda _pdf: _auto("", infracao="Y", pdf_encontrado=True))
    cliente = pap.AutoClient(store, rate=1000, fonte=fonte)

    novo = cliente.consultar_auto("20250000001", "AI")
    fora = cliente.consultar_auto("20160000003", "AI")
    cliente.consultar_auto("20250000001", "AI")  # agora vem do cache
    cliente.consultar_auto("20160000003", "AI")  # "não achei" é consultado de novo

    assert (novo.numero, novo.infracao, novo.pdf_encontrado) == (AUTO_PASSEIO, "Y", True)
    assert (fora.numero, fora.pdf_encontrado) == (AUTO_FORA, False)
    assert fonte.consultas == [AUTO_PASSEIO, AUTO_FORA, AUTO_FORA]


# ---------- Regra: decisão cujos autos não têm PDF no SIF (legado nem novo) fica de fora ----------


@pytest.mark.parametrize(
    ("encontrados", "fora"),
    [([False], True), ([False, False], True), ([False, True], False), ([True], False), ([], False)],
)
def test_regra_de_descarte(encontrados: list[bool], fora: bool) -> None:
    autos = [_auto(f"2025000000{i}AI", pdf_encontrado=ok) for i, ok in enumerate(encontrados)]

    assert pap.autos_sem_pdf(autos) is fora


class _Baixador:
    def ensure_file(self, *_args: object, **_kwargs: object) -> str:
        return "exists"


@pytest.mark.parametrize(
    ("autos", "status"),
    [
        (AUTO_PASSEIO, "ok"),
        (AUTO_FORA, "skip"),
        (f"{AUTO_FORA}, {AUTO_PASSEIO}", "ok"),
        ("sem número de auto", "ok"),
    ],
)
def test_decisao_entra_ou_fica_de_fora(
    autos: str, status: str, store: pap.IndexStore, fonte: FonteFalsa, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    texto = f"Assunto: cancelamento do(s) auto(s) n° {autos}\n\nDISPOSITIVO DA DECISÃO\nIndeferido."
    monkeypatch.setattr(pap, "_extrair_texto", lambda _item: texto)
    monkeypatch.setattr(pap, "_parse_auto_pdf", lambda _pdf: _auto("", infracao="Y", pdf_encontrado=True))
    item = pap.DownloadItem("f1", "voto.pdf", "10", tmp_path / "voto.pdf", "1a_instancia")

    resultado = pap.process_item(
        item, tmp_path / "brutos", _Baixador(), pap.AutoClient(store, 1000, fonte), False, False
    )

    assert resultado.status == status
    if status == "skip":
        assert resultado.motivo == pap.MOTIVO_SEM_PDF


# ---------- Leitura do PDF do auto ----------


def test_campos_lidos_do_texto_do_auto() -> None:
    texto = (
        f"NOME (RAZÃO SOCIAL OU PESSOA FÍSICA): {AUTUADO}\n"
        "NOME FANTASIA: PADARIA\n"
        "ATO OU FATO CONSTITUTIVO DA INFRAÇÃO: DEIXAR DE ROÇAR O LOTE\n"
        "DESCRIÇÃO COMPLEMENTAR: mato alto\n"
        "DISPOSITIVO LEGAL TRANSGREDIDO: LEI 8616/03 - ART. 12\n"
        "DATA DE VISTORIA: 01/02/2025\n"
    )

    campos = pap._extract_from_text(texto)

    assert campos["autuado"] == AUTUADO
    assert campos["infracao"] == "DEIXAR DE ROÇAR O LOTE"
    assert campos["dispositivo_legal_transgredido"] == "LEI 8616/03 - ART. 12"
    assert pap._first_lei(campos["dispositivo_legal_transgredido"]) == "LEI 8616/03"


# ---------- PDF do SIF novo (duas colunas, sem tabelas) ----------


def _pdf_com_textos(textos: list[tuple[float, float, str]]) -> bytes:
    """PDF mínimo (A4, Helvetica 7) com cada texto na posição (x, topo), como o pdfplumber mede."""

    def escapa(texto: str) -> str:
        return texto.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    comandos = " ".join(f"1 0 0 1 {x} {842 - topo - 7} Tm ({escapa(texto)}) Tj" for x, topo, texto in textos)
    conteudo = f"BT /F1 7 Tf {comandos} ET".encode("cp1252")
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> "
        b"/Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(conteudo) + conteudo + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    pdf = b"%PDF-1.4\n"
    posicoes = []
    for numero, objeto in enumerate(objetos, start=1):
        posicoes.append(len(pdf))
        pdf += b"%d 0 obj\n" % numero + objeto + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % posicao for posicao in posicoes)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref)
    return pdf


def _auto_do_sif_novo(com_iptu: bool) -> bytes:
    esq, dir_ = 32, 309
    textos = [
        (259, 33, "AUTO DE INFRAÇÃO 20260000001AI"),
        (esq, 60, "01 - IDENTIFICAÇÃO DO AUTUADO"),
        (esq, 76, "NOME/RAZÃO SOCIAL:"),
        (dir_, 76, "CPF/CNPJ:"),
        (esq, 86, AUTUADO),
        (dir_, 86, "00.000.000/0001-00"),
        (esq, 103, "02 - DADOS DA VISTORIA"),
        (esq, 119, "DATA DA CONSTATAÇÃO:"),
        (dir_, 119, "DOCUMENTO DE ORIGEM:"),
        (esq, 129, "10/09/2026 13:59"),
        (dir_, 129, "20260000002"),
        (esq, 145, "LOCAL DA CONSTATAÇÃO:"),
        (esq, 155, "RUA DAS FLORES, 10, Centro, Belo Horizonte/MG"),
        (esq, 172, "03 - TERMOS DA INFRAÇÃO COMETIDA"),
        (esq, 189, "DESCRIÇÃO DA INFRAÇÃO:"),
        (dir_, 189, "DETALHAMENTO RELACIONADO:"),
        (esq, 199, "Instalar engenho de publicidade em"),
        (dir_, 199, "Detalhamento único."),
        (esq, 208, "propriedade sem licença."),
        (esq, 223, "DESCRIÇÃO COMPLEMENTAR:"),
        (esq, 233, "CONSTATADO NO LOCAL."),
        (esq, 248, "DISPOSITIVO LEGAL TRANSGREDIDO:"),
        (dir_, 248, "PRAZO PARA DEFESA CONTRA ESTE DOCUMENTO:"),
        (esq, 258, "Lei 4253/85 - Art. 4º, Decreto 16529/16,"),
        (dir_, 258, "15 dias"),
        (esq, 267, "Art. 37, caput, I"),
        (esq, 280, "04 - PENALIDADE IMPOSTA"),
        (esq, 292, "VALOR DA MULTA (R$):"),
        (dir_, 292, "GRADAÇÃO:"),
        (esq, 302, "R$ 2.973,96"),
        (dir_, 302, "Leve"),
    ]
    if com_iptu:
        textos += [(dir_, 145, "ÍNDICE CADASTRAL (Nº IPTU):"), (dir_, 155, "000000 000 0000")]
    return _pdf_com_textos(textos)


@pytest.mark.parametrize("com_iptu", [True, False])
def test_campos_do_pdf_do_sif_novo_por_coluna(com_iptu: bool) -> None:
    info = pap._parse_auto_pdf(_auto_do_sif_novo(com_iptu))

    assert info.pdf_encontrado
    assert info.autuado == AUTUADO
    assert info.infracao == "INSTALAR ENGENHO DE PUBLICIDADE EM PROPRIEDADE SEM LICENÇA."
    assert info.local_constatacao == "RUA DAS FLORES, 10, CENTRO, BELO HORIZONTE/MG"
    # "85 - Art." no meio do valor não é cabeçalho de seção; a coluna da direita (prazo) não entra.
    assert info.dispositivo_legal_transgredido == "LEI 4253/85 - ART. 4º, DECRETO 16529/16, ART. 37, CAPUT, I"
    assert info.lei == "LEI 4253/85"


# ---------- Pendências: falha guardada para a próxima rodada ----------


def test_pendencia_conta_as_vezes_e_sai_quando_a_decisao_e_processada(store: pap.IndexStore) -> None:
    assert store.save_pendencia("f1", "voto1.pdf", "ErroFonteAutos: HTTP 503") == 1
    assert store.save_pendencia("f1", "voto1.pdf", "ErroFonteAutos: HTTP 502") == 2
    store.save_pendencia("f2", "voto2.pdf", "TimeoutError")
    assert store.pendencias() == [
        ("f1", "voto1.pdf", "ErroFonteAutos: HTTP 502", 2),
        ("f2", "voto2.pdf", "TimeoutError", 1),
    ]

    store.save_voto(_registro("f1", [_auto(AUTO_PASSEIO, pdf_encontrado=True)]))
    store.save_skip("f2", "voto2.pdf", pap.MOTIVO_SEM_PDF)

    assert store.pendencias() == []
    assert store.skip_ids(pap.MOTIVO_SEM_PDF) == {"f2"}
    assert store.skip_ids(pap.MOTIVO_FORA_DO_LEGADO) == set()


def test_auto_com_erro_no_sif_desiste_depois_das_tentativas(
    store: pap.IndexStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FonteForaDoAr:
        consultas = 0

        def entrar(self) -> None: ...

        def pdf_do_auto(self, auto: str) -> bytes | None:
            FonteForaDoAr.consultas += 1
            raise pap.ErroFonteAutos("O SIF respondeu HTTP 503")

    monkeypatch.setattr("baixar_e_organizar_por_ato.time.sleep", lambda _s: None)

    with pytest.raises(pap.ErroFonteAutos, match="503"):
        pap.AutoClient(store, 1000, FonteForaDoAr()).consultar_auto("20260000001", "AI")
    assert FonteForaDoAr.consultas == pap.TENTATIVAS_SIF


def test_auto_de_interdicao_do_sif_novo_sem_o_paragrafo_abaixo_do_dispositivo() -> None:
    esq, dir_ = 32, 309
    pdf = _pdf_com_textos(
        [
            (259, 33, "AUTO DE INTERDIÇÃO 20260000001AT"),
            (esq, 76, "NOME/RAZÃO SOCIAL:"),
            (dir_, 76, "CPF/CNPJ:"),
            (esq, 86, AUTUADO),
            (esq, 103, "02 - TERMOS DA INFRAÇÃO COMETIDA"),
            (esq, 119, "LOCAL DA CONSTATAÇÃO:"),
            (esq, 129, "AVENIDA BRASIL, 100, Centro, Belo Horizonte/MG"),
            (esq, 145, "ATO OU FATO CONSTITUTIVO DA INTERDIÇÃO:"),
            (esq, 155, "Exercer atividade sem possibilidade de regularização."),
            (esq, 172, "DISPOSITIVO LEGAL TRANSGREDIDO:"),
            (esq, 182, "Lei 8616/03 - Art. 317, III"),
            (esq, 192, "Pelo presente, o autuado fica obrigado a manter a atividade interditada."),
            (esq, 208, "TIPO DE INTERDIÇÃO:"),
            (esq, 218, "Parcial"),
        ]
    )

    info = pap._parse_auto_pdf(pdf)

    assert info.infracao == "EXERCER ATIVIDADE SEM POSSIBILIDADE DE REGULARIZAÇÃO."
    assert info.dispositivo_legal_transgredido == "LEI 8616/03 - ART. 317, III"
    assert info.lei == "LEI 8616/03"


def test_relatorio_de_orientacao_do_sif_novo_usa_o_motivo_da_vistoria() -> None:
    esq, dir_ = 32, 309
    pdf = _pdf_com_textos(
        [
            (259, 33, "RELATÓRIO DE ORIENTAÇÃO 20260000001RO"),
            (esq, 60, "01 - IDENTIFICAÇÃO DO FISCALIZADO"),
            (esq, 76, "NOME/RAZÃO SOCIAL:"),
            (dir_, 76, "NOME FANTASIA:"),
            (esq, 86, AUTUADO),
            (esq, 103, "02 - DADOS DA VISTORIA"),
            (esq, 119, "LOCAL DE EXECUÇÃO:"),
            (dir_, 119, "ÍNDICE CADASTRAL (Nº IPTU):"),
            (esq, 129, "RUA DAS FLORES, 10, Centro, Belo Horizonte/MG"),
            (esq, 146, "03 - MOTIVO DA VISTORIA"),
            (esq, 156, "ORIENTAÇÃO SOBRE POLUIÇÃO SONORA"),
            (esq, 172, "04 - ORIENTAÇÕES"),
            (esq, 182, "ADEQUAR O ISOLAMENTO ACÚSTICO"),
        ]
    )

    info = pap._parse_auto_pdf(pdf)

    assert info.autuado == AUTUADO
    assert info.local_constatacao == "RUA DAS FLORES, 10, CENTRO, BELO HORIZONTE/MG"
    assert info.infracao == "ORIENTAÇÃO SOBRE POLUIÇÃO SONORA"
    assert (info.dispositivo_legal_transgredido, info.lei) == ("", "")
