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


# ---------- Regra: decisão cujos autos não estão na fonte fica de fora ----------


@pytest.mark.parametrize(
    ("encontrados", "fora"),
    [([False], True), ([False, False], True), ([False, True], False), ([True], False), ([], False)],
)
def test_regra_de_descarte(encontrados: list[bool], fora: bool) -> None:
    autos = [_auto(f"2025000000{i}AI", pdf_encontrado=ok) for i, ok in enumerate(encontrados)]

    assert pap.fora_do_sif_legado(autos) is fora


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
        assert resultado.motivo == pap.MOTIVO_FORA_DO_LEGADO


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
