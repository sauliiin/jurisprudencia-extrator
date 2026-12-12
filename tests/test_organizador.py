"""Organizador por LEI/ATO: leitura do voto, filtro de não-decisões, consulta dos autos e pastas."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import AUTO_ART, AUTO_FORA, AUTO_PASSEIO, FonteFalsa

import baixar_e_organizar_por_ato as bo


def _voto(autos: str, extra: str = "") -> str:
    return (
        f"PROCESSO 31.00766504_2025-64\nAssunto: cancelamento do(s) auto(s) n° {autos}\n\n"
        f"Relatório\n{extra}\nDISPOSITIVO DA DECISÃO\nIndeferido."
    )


def test_assunto_autos_e_protocolo() -> None:
    texto = _voto(f"{AUTO_PASSEIO} e {AUTO_ART}")

    assunto = bo._extract_assunto(texto)

    assert assunto == f"cancelamento do(s) auto(s) n° {AUTO_PASSEIO} e {AUTO_ART}"
    assert bo.AUTO_RE.findall(assunto) == [("20250000001", "AI"), ("20250000002", "AN")]
    assert bo._extract_protocolo("voto.pdf", texto) == "31.00766504_2025-64"
    assert bo._DECISAO_RE.search(texto)


@pytest.mark.parametrize(
    ("nome", "texto", "motivo"),
    [
        ("ATA 450.pdf", "Ata da 450ª Sessão Ordinária da Junta", "ata de sessao"),
        ("controle.pdf", "CONTROLE DE VOTAÇÃO dos processos", "controle de votacao"),
        ("voto.pdf", _voto(AUTO_PASSEIO), ""),
    ],
)
def test_documentos_de_sessao_nao_sao_decisoes(nome: str, texto: str, motivo: str) -> None:
    assert bo.motivo_documento_de_sessao_nao_decisao(nome, texto) == motivo


@pytest.mark.parametrize(
    ("ato", "pasta"),
    [
        # 7 palavras, sem o conectivo solto no fim ("EM")
        (
            "DEIXAR DE CONSTRUIR, MANTER OU CONSERVAR EM PERFEITO 1 ESTADO O PASSEIO",
            "DEIXAR DE CONSTRUIR, MANTER OU CONSERVAR",
        ),
        # números e "AFERIDA" de colunas vizinhas saem antes do corte
        ("EXECUTAR OBRA AFERIDA 31.361,93 SEM ALVARÁ DE CONSTRUÇÃO", "EXECUTAR OBRA SEM ALVARÁ DE CONSTRUÇÃO"),
        # a mesma frase em caixas diferentes cai na mesma pasta
        ("edificaçãO irregular", "EDIFICAÇÃO IRREGULAR"),
        ("", ""),
    ],
)
def test_nome_da_pasta_do_ato(ato: str, pasta: str) -> None:
    assert bo.nome_pasta_do_ato(ato) == pasta


def test_ato_extraido_do_texto_do_auto() -> None:
    texto = "ATO OU FATO CONSTITUTIVO DA INFRAÇÃO\nDEIXAR DE ROÇAR 12 O LOTE\nDESCRIÇÃO COMPLEMENTAR\nx"

    assert bo._extract_ato(texto) == "DEIXAR DE ROÇAR O LOTE"


def test_consulta_le_lei_e_ato(fonte: FonteFalsa, pdf_falso: object) -> None:
    sif = bo.SifClient(rate=1000, fonte=fonte)

    assert sif.consultar_auto("20250000001", "AI") == (
        "LEI 8616/03",
        "DEIXAR DE CONSTRUIR, MANTER OU CONSERVAR EM PERFEITO ESTADO O PASSEIO",
    )
    assert sif.consultar_auto("20160000003", "AI") == (None, None)  # fora da fonte: sem lei nem ato
    sif.consultar_auto("20250000001", "AI")
    assert fonte.consultas == [AUTO_PASSEIO, AUTO_FORA]  # a repetição vem do cache


def _organizar(tmp_path: Path, nome: str, texto: str, sif: bo.SifClient, db: bo.CacheDB, monkeypatch) -> bo.Stats:
    voto = tmp_path / "baixados" / nome
    voto.parent.mkdir(parents=True, exist_ok=True)
    voto.write_bytes(b"%PDF-1.4 voto")
    monkeypatch.setattr(bo, "_extrair_texto", lambda _item: texto)
    stats = bo.Stats()
    bo._organizar(
        bo.DownloadItem(f"id-{nome}", nome, "13", voto, "1a_instancia"), sif, tmp_path / "saida", stats, None, db
    )
    return stats


def test_organiza_por_lei_e_ato(
    tmp_path: Path, fonte: FonteFalsa, pdf_falso: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = bo.CacheDB(tmp_path / "cache.db")
    sif = bo.SifClient(rate=1000, fonte=fonte)

    stats = _organizar(
        tmp_path, "dois_autos.pdf", _voto(f"{AUTO_PASSEIO}, {AUTO_ART} e {AUTO_FORA}"), sif, db, monkeypatch
    )

    copias = sorted(str(p.relative_to(tmp_path / "saida")) for p in (tmp_path / "saida").rglob("*.pdf"))
    assert copias == [
        "1a_instancia/LEI 7647_99/DEIXAR DE MANTER CÓPIA DA ART/dois_autos.pdf",
        "1a_instancia/LEI 8616_03/DEIXAR DE CONSTRUIR, MANTER OU CONSERVAR/dois_autos.pdf",
    ]
    assert stats.snapshot()["organized"] == 2
    assert [lei for lei, _ in db.get_pares("id-dois_autos.pdf") or []] == ["LEI 8616/03", "LEI 7647/99"]


def test_decisao_so_com_auto_fora_da_fonte_fica_sem_ato(
    tmp_path: Path, fonte: FonteFalsa, pdf_falso: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = bo.CacheDB(tmp_path / "cache.db")
    sif = bo.SifClient(rate=1000, fonte=fonte)

    stats = _organizar(tmp_path, "fora.pdf", _voto(AUTO_FORA), sif, db, monkeypatch)

    assert stats.snapshot()["sem_ato"] == 1
    assert db.get_pares("id-fora.pdf") == []
    assert not (tmp_path / "saida").exists()


def test_pares_do_cache_nao_consultam_a_fonte(
    tmp_path: Path, fonte: FonteFalsa, pdf_falso: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = bo.CacheDB(tmp_path / "cache.db")
    db.save_pares("id-guardado.pdf", [("LEI 8616/03", "DEIXAR DE ROÇAR O LOTE")])
    sif = bo.SifClient(rate=1000, fonte=fonte)

    _organizar(tmp_path, "guardado.pdf", _voto(AUTO_PASSEIO), sif, db, monkeypatch)

    assert fonte.consultas == []
    assert (tmp_path / "saida/1a_instancia/LEI 8616_03/DEIXAR DE ROÇAR O LOTE/guardado.pdf").exists()


@pytest.mark.parametrize(
    "texto",
    [
        "Ata da 450ª Sessão Ordinária. DISPOSITIVO DA DECISÃO em vários processos.",
        "Ofício sem decisão nenhuma.",
    ],
)
def test_nao_decisao_nao_consulta_a_fonte(
    tmp_path: Path, texto: str, fonte: FonteFalsa, pdf_falso: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = bo.CacheDB(tmp_path / "cache.db")
    stats = _organizar(tmp_path, "doc.pdf", texto, bo.SifClient(rate=1000, fonte=fonte), db, monkeypatch)

    assert stats.snapshot()["sem_ato"] == 1
    assert fonte.consultas == []


def _http_error(status: int) -> Exception:
    import httplib2
    from googleapiclient.errors import HttpError

    return HttpError(resp=httplib2.Response({"status": status}), content=b"{}")


def test_arquivo_apagado_do_drive_nao_e_tentado_de_novo(monkeypatch):
    monkeypatch.setattr(bo.time, "sleep", lambda s: pytest.fail("não devia esperar"))
    chamadas = []

    def baixar():
        chamadas.append(1)
        raise _http_error(404)

    with pytest.raises(Exception, match="404"):
        bo._retry(baixar, what="Download apagado.pdf")
    assert len(chamadas) == 1


def test_falha_passageira_continua_sendo_repetida(monkeypatch):
    esperas = []
    monkeypatch.setattr(bo.time, "sleep", esperas.append)
    respostas = iter([_http_error(503), ConnectionError("rede"), "ok"])

    def baixar():
        r = next(respostas)
        if isinstance(r, Exception):
            raise r
        return r

    assert bo._retry(baixar, what="Download lento.pdf") == "ok"
    assert len(esperas) == 2


def test_tarefa_sem_interacao_nao_abre_navegador_para_o_google(tmp_path, monkeypatch):
    monkeypatch.setenv("SEM_INTERACAO", "1")
    (tmp_path / "credentials.json").write_text("{}")
    monkeypatch.setattr(
        bo.InstalledAppFlow, "from_client_secrets_file", lambda *a, **k: pytest.fail("abriu o navegador")
    )
    with pytest.raises(RuntimeError, match="autorize o Drive"):
        bo._load_creds(tmp_path / "credentials.json", tmp_path / "token.json")
