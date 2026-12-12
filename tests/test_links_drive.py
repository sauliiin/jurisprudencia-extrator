"""Envio à pasta pública do Drive do que ainda não tem link (Drive falso em memória)."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pytest

import atualizar_links_drive_publico as links

PASTA = "pasta-publica"
PASTA_1A = "pasta-1a"


class _Chamada:
    def __init__(self, resultado):
        self.resultado = resultado

    def execute(self):
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return self.resultado


class DriveFalso:
    """files().list() devolve os filhos de uma pasta (ou, na busca por nome, as pastas do app);
    files().create() e permissions().create() guardam o que foi criado."""

    def __init__(self, filhos: dict[str, list[dict]] | None = None, do_app: list[dict] | None = None) -> None:
        self.filhos = filhos or {}
        self.do_app = do_app or []
        self.criados: list[dict] = []
        self.permissoes: list[tuple[str, dict]] = []

    def files(self):
        return self

    def permissions(self):
        drive = self

        class _Permissoes:
            def create(self, fileId: str, body: dict, **_):
                drive.permissoes.append((fileId, body))
                return _Chamada({"id": "perm"})

        return _Permissoes()

    def list(self, q: str, **_):
        if q.startswith("name = "):
            return _Chamada({"files": self.do_app})
        pasta = q.split("'")[1]
        return _Chamada({"files": self.filhos.get(pasta, [])})

    def create(self, body: dict, media_body=None, **_):
        novo = {"id": f"novo-{len(self.criados)}", "name": body["name"], "parents": body.get("parents", [])}
        if media_body is not None:
            novo["conteudo"] = Path(media_body._filename).read_bytes()
        self.criados.append(novo)
        return _Chamada(novo)


def _jsonl(tmp_path: Path, *file_ids: str) -> Path:
    arquivo = tmp_path / "votos.jsonl"
    arquivo.write_text("".join(json.dumps({"file_id": f}) + "\n" for f in file_ids), encoding="utf-8")
    return arquivo


def _bruto(pasta: Path, relativo: str, conteudo: bytes = b"%PDF voto") -> None:
    destino = pasta / relativo
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(conteudo)


def test_caminho_relativo_vale_em_qualquer_pasta_ou_maquina():
    assert links._relativo("/home/a/antigo/votos_brutos/1a_instancia/v.pdf") == Path("1a_instancia/v.pdf")
    assert links._relativo("/app/votos_brutos/2a_instancia/v.docx") == Path("2a_instancia/v.docx")
    assert links._relativo("/outro/lugar/v.pdf") == Path("v.pdf")


def test_envia_so_o_que_falta_na_subpasta_da_instancia(tmp_path):
    brutos = tmp_path / "votos_brutos"
    _bruto(brutos, "1a_instancia/novo.pdf")
    _bruto(brutos, "1a_instancia/ja_la.pdf")
    drive = DriveFalso({PASTA: [{"id": PASTA_1A, "name": "1a_instancia", "mimeType": links.FOLDER_MIME}]})
    by_name = defaultdict(list, {"ja_la.pdf": [{"id": "antigo"}]})
    caminhos = {"A": Path("1a_instancia/novo.pdf"), "B": Path("1a_instancia/ja_la.pdf")}

    enviados, falhas = links.enviar_faltantes(
        drive, None, PASTA, _jsonl(tmp_path, "A", "B", "SEM_INDICE"), by_name, caminhos, brutos
    )

    assert (enviados, falhas) == (1, 0)
    assert [(c["name"], c["parents"]) for c in drive.criados] == [("novo.pdf", [PASTA_1A])]
    assert by_name["novo.pdf"][0]["id"] == "novo-0"  # entra no casamento dos links


def test_cria_a_subpasta_que_falta_uma_vez_so(tmp_path):
    brutos = tmp_path / "votos_brutos"
    _bruto(brutos, "2a_instancia/a.pdf")
    _bruto(brutos, "2a_instancia/b.pdf")
    drive = DriveFalso()
    caminhos = {"A": Path("2a_instancia/a.pdf"), "B": Path("2a_instancia/b.pdf")}

    links.enviar_faltantes(drive, None, PASTA, _jsonl(tmp_path, "A", "B"), defaultdict(list), caminhos, brutos)

    pastas = [c for c in drive.criados if "conteudo" not in c]
    assert [(p["name"], p["parents"]) for p in pastas] == [("2a_instancia", [PASTA])]
    assert {c["name"]: c["parents"] for c in drive.criados if "conteudo" in c} == {
        "a.pdf": [pastas[0]["id"]],
        "b.pdf": [pastas[0]["id"]],
    }


def test_copia_bruta_perdida_e_baixada_de_novo_da_origem(tmp_path, monkeypatch):
    brutos = tmp_path / "votos_brutos"
    baixados = []

    def baixar(servico, item):
        baixados.append((servico, item.file_id, item.destination))
        item.destination.parent.mkdir(parents=True, exist_ok=True)
        item.destination.write_bytes(b"%PDF da origem")

    monkeypatch.setattr(links, "_do_download", baixar)
    drive = DriveFalso({PASTA: [{"id": PASTA_1A, "name": "1a_instancia", "mimeType": links.FOLDER_MIME}]})
    caminhos = {"A": Path("1a_instancia/perdido.pdf")}

    enviados, _ = links.enviar_faltantes(
        drive, "leitura", PASTA, _jsonl(tmp_path, "A"), defaultdict(list), caminhos, brutos
    )

    assert enviados == 1
    assert baixados == [("leitura", "A", brutos / "1a_instancia/perdido.pdf")]
    assert drive.criados[0]["conteudo"] == b"%PDF da origem"


def test_arquivo_apagado_na_origem_conta_falha_e_os_outros_seguem(tmp_path, monkeypatch):
    brutos = tmp_path / "votos_brutos"
    _bruto(brutos, "1a_instancia/ok.pdf")

    def apagado(servico, item):
        raise links.HttpError(type("R", (), {"status": 404, "reason": "Not Found"})(), b"apagado")

    monkeypatch.setattr(links, "_do_download", apagado)
    monkeypatch.setattr(links._retry.__globals__["time"], "sleep", lambda s: pytest.fail("não devia esperar"))
    drive = DriveFalso({PASTA: [{"id": PASTA_1A, "name": "1a_instancia", "mimeType": links.FOLDER_MIME}]})
    caminhos = {"A": Path("1a_instancia/sumiu.pdf"), "B": Path("1a_instancia/ok.pdf")}

    enviados, falhas = links.enviar_faltantes(
        drive, None, PASTA, _jsonl(tmp_path, "A", "B"), defaultdict(list), caminhos, brutos
    )

    assert (enviados, falhas) == (1, 1)
    assert [c["name"] for c in drive.criados] == ["ok.pdf"]


def test_sem_token_de_envio_so_avisa(tmp_path, capsys):
    assert links.servico_de_envio(tmp_path / "token_envio.json") is None
    assert "não são enviadas" in capsys.readouterr().out


def test_token_de_envio_vencido_so_avisa_e_nao_derruba_o_passo(tmp_path, monkeypatch, capsys):
    token = tmp_path / "token_envio.json"
    token.write_text("{}", encoding="utf-8")

    class Vencido:
        valid = False

        def refresh(self, _):
            raise links.RefreshError("invalid_grant: Bad Request")

    monkeypatch.setattr(links.Credentials, "from_authorized_user_file", lambda *a, **k: Vencido())
    assert links.servico_de_envio(token) is None
    saida = capsys.readouterr().out
    assert "invalid_grant" in saida
    assert "--autorizar-envio" in saida
    assert token.read_text(encoding="utf-8") == "{}"  # o token vencido não é sobrescrito


def test_pasta_do_app_ja_criada_e_reaproveitada():
    drive = DriveFalso(do_app=[{"id": "pasta-do-app"}])
    assert links.pasta_de_envio(drive) == "pasta-do-app"
    assert drive.criados == []
    assert drive.permissoes == []


def test_pasta_do_app_nasce_aberta_so_para_leitura():
    drive = DriveFalso()

    pasta = links.pasta_de_envio(drive)

    assert [(c["name"], c["id"]) for c in drive.criados] == [(links.PASTA_ENVIO, pasta)]
    assert drive.permissoes == [(pasta, {"type": "anyone", "role": "reader"})]


def test_envio_usa_so_o_escopo_que_o_google_libera_sem_verificacao():
    assert links.ESCOPOS_ENVIO == ["https://www.googleapis.com/auth/drive.file"]
