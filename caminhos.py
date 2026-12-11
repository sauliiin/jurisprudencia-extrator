"""Onde fica o que o extrator publica: a pasta do site (repositório jurisprudencia-juntas).

O extrator grava site_data/*.jsonl e marco_atualizacao.json na pasta do site, que o site, a API e o
agente consomem. SITE_DIR aponta para essa pasta; sem a variável, usa ../jurisprudencia-juntas.
Os caminhos relativos das opções (--jsonl site_data/votos.jsonl, --marco ...) valem a partir dela,
e assim continuam relativos no marco, que é versionado e público.
"""

from __future__ import annotations

import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
SITE = Path(os.environ.get("SITE_DIR") or RAIZ.parent / "jurisprudencia-juntas")
SITE_DATA = SITE / "site_data"
AUTOS_DO_SITE = SITE / "site_publico" / "Autos"


def no_site(valor: str | Path) -> Path:
    """Caminho dentro da pasta do site (o absoluto fica como está)."""
    caminho = Path(valor)
    return caminho if caminho.is_absolute() else SITE / caminho
