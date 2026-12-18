"""PDF dos autos guardado no Drive e na lista do site (Drive e fonte de autos falsos)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from test_acervo_publico import _pdf_com_textos

import atualizar_autos_drive as autos_drive
from fonte_autos import ErroFonteAutos

PDF = b"%PDF-1.7 auto"


class _Chamada:
    def __init__(self, resultado: dict) -> None:
        self.resultado = resultado

    def execute(self) -> dict:
        return self.resultado


class DriveFalso:
    def __init__(self) -> None:
        self.criados: list[dict] = []
        self._trava = threading.Lock()

    def files(self):
        return self

    def create(self, body: dict, media_body=None, **_):
        with self._trava:
            novo = {"id": f"novo-{len(self.criados)}", "name": body["name"], "parents": body["parents"]}
            novo["conteudo"] = media_body.getbytes(0, media_body.size())
            self.criados.append(novo)
        return _Chamada(novo)


class FonteFalsa:
    def __init__(self, pdfs: dict[str, bytes], quebrados: set[str]) -> None:
        self.pdfs = pdfs
        self.quebrados = quebrados
        self.fechada = False

    def entrar(self) -> None: ...

    def pdf_do_auto(self, auto: str) -> bytes | None:
        if auto in self.quebrados:
            raise ErroFonteAutos("O SIF respondeu HTTP 503")
        return self.pdfs.get(auto)

    def fechar(self) -> None:
        self.fechada = True


def _site(tmp_path: Path, autos_por_decisao: list[list[tuple[str, bool]]], lista: dict[str, str]) -> Path:
    (tmp_path / "site_data").mkdir()
    (tmp_path / "site_publico" / "Autos").mkdir(parents=True)
    linhas = [
        json.dumps({"file_id": f"f{i}", "autos": [{"numero": n, "pdf_encontrado": ok} for n, ok in autos]})
        for i, autos in enumerate(autos_por_decisao)
    ]
    (tmp_path / "site_data" / "votos.jsonl").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    manifesto = {"gerado_em": "2026-07-29", "modo": "drive", "folder_id": "pasta-antiga", "total": len(lista)}
    manifesto["autos"] = lista
    (tmp_path / "site_publico" / "Autos" / "manifest.json").write_text(json.dumps(manifesto), encoding="utf-8")
    return tmp_path / "site_publico" / "Autos" / "manifest.json"


@pytest.fixture
def ambiente(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    drive = DriveFalso()
    na_pasta: list[dict] = []
    monkeypatch.setattr(autos_drive, "no_site", lambda valor: tmp_path / valor)
    monkeypatch.setattr(autos_drive, "servico_de_envio", lambda _token: drive)
    monkeypatch.setattr(autos_drive, "pasta_de_envio", lambda _envio: "pasta-do-app")
    monkeypatch.setattr(autos_drive, "_subpasta", lambda _e, _pai, nome, _s: f"pasta-{nome}")
    monkeypatch.setattr(autos_drive, "_iter_children", lambda _e, pasta: na_pasta if pasta == "pasta-autos" else [])
    monkeypatch.setattr("baixar_e_organizar_por_ato.time.sleep", lambda _s: None)
    monkeypatch.setattr("sys.argv", ["atualizar_autos_drive.py"])
    # PDFs falsos: o "número impresso" é o número contido nos bytes.
    monkeypatch.setattr(autos_drive, "numero_confere", lambda pdf, auto: auto.encode() in pdf)
    return drive, na_pasta


def test_chave_do_auto_como_o_site_usa():
    assert autos_drive.chave_do_auto(" 2026.0105730-ai ") == "20260105730AI"
    assert autos_drive.chave_do_auto(None) == ""


def test_sobe_so_os_que_faltam_retoma_os_ja_enviados_e_deixa_falha_para_amanha(
    tmp_path: Path, ambiente, monkeypatch: pytest.MonkeyPatch
):
    drive, na_pasta = ambiente
    manifesto_path = _site(
        tmp_path,
        [
            [("20160000001AI", True), ("20260000002AN", True)],
            [("20260000003AE", True), ("20260000004AT", True), ("20260000005RO", False)],
            [("20260000006AI", True), ("20260000007AF", True)],
        ],
        {"20160000001AI": "antigo-1"},
    )
    na_pasta.append({"id": "ja-subiu", "name": "20260000003AE.pdf", "mimeType": "application/pdf"})
    fonte = FonteFalsa(
        {
            "20260000002AN": PDF + b" 20260000002AN",
            "20260000004AT": PDF + b" 20260000004AT",
            "20260000007AF": PDF + b" 20260000099AN",  # o legado devolveu o PDF de outro auto
        },
        quebrados={"20260000006AI"},
    )
    monkeypatch.setattr(autos_drive, "carregar_fonte", lambda: fonte)

    assert autos_drive.main() == 1  # sobrou um auto com falha

    manifesto = json.loads(manifesto_path.read_text(encoding="utf-8"))
    assert manifesto["autos"] == {
        "20160000001AI": "antigo-1",
        "20260000002AN": manifesto["autos"]["20260000002AN"],
        "20260000003AE": "ja-subiu",
        "20260000004AT": manifesto["autos"]["20260000004AT"],
    }
    assert manifesto["total"] == 4
    assert manifesto["folder_id"] == "pasta-antiga"
    assert "\n" not in manifesto_path.read_text(encoding="utf-8").strip()  # compacto, como o site usa
    enviados = {item["name"]: item for item in drive.criados}
    assert set(enviados) == {"20260000002AN.pdf", "20260000004AT.pdf"}
    assert enviados["20260000004AT.pdf"]["conteudo"] == PDF + b" 20260000004AT"
    assert "20260000007AF" not in manifesto["autos"]  # PDF de outro auto não sobe
    assert all(item["parents"] == ["pasta-autos"] for item in drive.criados)
    assert fonte.fechada


def test_sem_auto_faltando_nao_abre_drive_nem_sif(tmp_path: Path, ambiente, monkeypatch: pytest.MonkeyPatch):
    _site(tmp_path, [[("20160000001AI", True), ("20260000005RO", False)]], {"20160000001AI": "antigo-1"})
    monkeypatch.setattr(autos_drive, "servico_de_envio", lambda _t: pytest.fail("não devia abrir o Drive"))
    monkeypatch.setattr(autos_drive, "carregar_fonte", lambda: pytest.fail("não devia abrir o SIF"))

    assert autos_drive.main() == 0


def test_numero_impresso_no_pdf_tem_que_ser_o_pedido():
    pdf = _pdf_com_textos([(40, 40, "AUTO DE NOTIFICAÇÃO"), (40, 60, "DATA IMPRESSÃO: 20220006273AN")])

    assert autos_drive.numero_confere(pdf, "20220006273AN")
    assert not autos_drive.numero_confere(pdf, "20220007520AF")
    assert not autos_drive.numero_confere(b"isto nao e pdf", "20220006273AN")
