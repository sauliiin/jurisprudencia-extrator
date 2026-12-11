"""O que o extrator publica vai para a pasta do site, com caminhos relativos a ela."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from pathlib import Path

import pytest

import caminhos


@pytest.fixture
def recarregar(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    yield monkeypatch
    monkeypatch.undo()
    importlib.reload(caminhos)


def test_site_padrao_ao_lado_do_extrator(recarregar: pytest.MonkeyPatch) -> None:
    recarregar.delenv("SITE_DIR", raising=False)
    importlib.reload(caminhos)

    assert caminhos.RAIZ.parent / "jurisprudencia-juntas" == caminhos.SITE
    assert caminhos.SITE_DATA == caminhos.SITE / "site_data"


def test_site_pela_variavel(recarregar: pytest.MonkeyPatch, tmp_path: Path) -> None:
    recarregar.setenv("SITE_DIR", str(tmp_path))
    importlib.reload(caminhos)

    assert caminhos.no_site("site_data/votos.jsonl") == tmp_path / "site_data/votos.jsonl"
    assert tmp_path / "site_publico" / "Autos" == caminhos.AUTOS_DO_SITE


def test_caminho_absoluto_fica_como_esta(tmp_path: Path) -> None:
    assert caminhos.no_site(tmp_path / "x.jsonl") == tmp_path / "x.jsonl"
