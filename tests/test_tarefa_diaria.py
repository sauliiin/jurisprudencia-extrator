"""Novas tentativas do extrator na tarefa diária (aws/tarefa_diaria.sh), com um atualizar.sh falso."""

import re
import subprocess
from pathlib import Path

import pytest

import preparar_acervo_publico as pap

SCRIPT = Path(__file__).resolve().parents[1] / "aws" / "tarefa_diaria.sh"


def _rodar(tmp_path, codigos):
    """Roda só a função rodar_extrator; cada execução do atualizar.sh sai com o próximo código."""
    funcao = re.search(r"(?ms)^rodar_extrator\(\) \{.*?^\}", SCRIPT.read_text(encoding="utf-8"))
    assert funcao
    (tmp_path / "codigos").write_text("\n".join(map(str, codigos)) + "\n")
    falso = tmp_path / "atualizar.sh"
    falso.write_text('#!/usr/bin/env bash\necho x >> rodadas\nexit "$(sed -n "$(wc -l < rodadas)p" codigos)"\n')
    falso.chmod(0o755)
    preparo = 'set -euo pipefail\nSITE=/site\nsleep() { echo "pausa $1"; }'
    comando = f"{preparo}\n{funcao[0]}\nrodar_extrator\necho seguiu\n"
    fim = subprocess.run(["bash", "-c", comando], cwd=tmp_path, capture_output=True, text=True, check=False)
    return fim.returncode, len((tmp_path / "rodadas").read_text().split()), fim.stdout


def test_sem_falha_roda_uma_vez(tmp_path):
    codigo, rodadas, saida = _rodar(tmp_path, [0])
    assert (codigo, rodadas) == (0, 1)
    assert "pausa" not in saida


def test_falha_passageira_espera_meia_hora_e_segue(tmp_path):
    codigo, rodadas, saida = _rodar(tmp_path, [2, 1, 0])
    assert (codigo, rodadas) == (0, 3)
    assert saida.count("pausa 1800") == 2
    assert saida.endswith("seguiu\n")


@pytest.mark.parametrize(("codigos", "rodadas"), [([2, 2, 2, 0], 3), ([pap.SAIDA_ACESSO_RECUSADO, 0], 1)])
def test_falha_persistente_ou_senha_recusada_encerra_a_tarefa(tmp_path, codigos, rodadas):
    codigo, feitas, saida = _rodar(tmp_path, codigos)
    assert (codigo, feitas) == (codigos[0], rodadas)
    assert "seguiu" not in saida
