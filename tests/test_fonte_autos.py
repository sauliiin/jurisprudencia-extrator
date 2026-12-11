"""Fonte de autos plugável: pasta de PDFs, conector por módulo e as mensagens de erro."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from fonte_autos import ErroFonteAutos, PastaDeAutos, carregar_fonte


def test_pasta_de_autos(tmp_path: Path) -> None:
    (tmp_path / "20250000001AI.pdf").write_bytes(b"lixo antes %PDF-1.4 auto")
    (tmp_path / "20250000002AI.pdf").write_bytes(b"<html>sem pdf</html>")
    fonte = PastaDeAutos(tmp_path)
    fonte.entrar()

    assert fonte.pdf_do_auto("20250000001AI") == b"%PDF-1.4 auto"
    assert fonte.pdf_do_auto("20250000002AI") is None  # não é PDF
    assert fonte.pdf_do_auto("20250000009AI") is None  # a fonte não tem


def test_pasta_inexistente(tmp_path: Path) -> None:
    with pytest.raises(ErroFonteAutos, match="não encontrada"):
        PastaDeAutos(tmp_path / "nao-existe").entrar()


def test_pasta_escolhida_pela_variavel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FONTE_AUTOS", f"pasta:{tmp_path}")

    fonte = carregar_fonte()

    assert isinstance(fonte, PastaDeAutos)
    assert fonte.pasta == tmp_path


def test_conector_por_modulo(monkeypatch: pytest.MonkeyPatch) -> None:
    modulo = types.ModuleType("conectores.de_teste")
    modulo.criar_fonte = lambda: "a fonte"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "conectores.de_teste", modulo)

    assert carregar_fonte("conectores.de_teste") == "a fonte"


def test_conector_ausente_explica_o_que_fazer() -> None:
    with pytest.raises(ErroFonteAutos, match="FONTE_AUTOS=pasta:"):
        carregar_fonte("conectores.nao_existe")


def test_conector_sem_criar_fonte(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "conectores.vazio", types.ModuleType("conectores.vazio"))

    with pytest.raises(ErroFonteAutos, match="criar_fonte"):
        carregar_fonte("conectores.vazio")


def test_dependencia_ausente_do_conector_nao_vira_conector_ausente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # O conector existe, mas importa algo que falta: o erro original sobe, sem ser mascarado.
    (tmp_path / "conector_quebrado.py").write_text("import pacote_que_nao_existe\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))

    with pytest.raises(ModuleNotFoundError, match="pacote_que_nao_existe"):
        carregar_fonte("conector_quebrado")
