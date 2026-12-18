#!/usr/bin/env python3
"""
Guarda no Drive o PDF dos autos do acervo que ainda não estão na lista do site.

No site, o número de cada auto abre o PDF do Drive listado em site_publico/Autos/manifest.json
({auto: file_id}). Auto fora da lista cai na página do SIF legado, que não existe para os autos
do SIF novo. Este passo pega os autos com PDF citados em site_data/votos.jsonl, baixa da fonte
de autos (legado ou SIF novo) o PDF dos que faltam na lista, sobe cada um para a subpasta
"autos" da pasta pública do app (token_envio.json, escopo drive.file) e grava a lista.

É retomável: o que já está na subpasta entra na lista sem subir de novo. O que falhar fica fora
da lista e é tentado na próxima rodada. Retorna 1 quando sobra auto sem PDF no Drive.

    python3 atualizar_autos_drive.py
    python3 atualizar_autos_drive.py --max 20   # teste
"""

from __future__ import annotations

import argparse
import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pdfplumber
from googleapiclient.http import MediaInMemoryUpload

from atualizar_links_drive_publico import (
    FOLDER_MIME,
    _iter_children,
    _now_iso,
    _read_json,
    _subpasta,
    pasta_de_envio,
    servico_de_envio,
)
from baixar_e_organizar_por_ato import _retry
from caminhos import no_site
from fonte_autos import carregar_fonte

MANIFESTO = "site_publico/Autos/manifest.json"
JSONL = "site_data/votos.jsonl"
SUBPASTA = "autos"
TENTATIVAS = 4
SALVAR_A_CADA = 100  # grava a lista no meio do caminho, para não perder o que já subiu


def chave_do_auto(numero: object) -> str:
    """O número como o site usa na lista: só letras e dígitos, em maiúsculas."""
    return "".join(ch for ch in str(numero or "") if ch.isalnum()).upper()


class PdfDeOutroAuto(Exception):
    """O SIF devolveu, para o número pedido, o PDF de outro auto."""


def numero_confere(pdf: bytes, auto: str) -> bool:
    """O PDF é mesmo desse auto? O legado às vezes devolve o PDF de outro número (ex.: pedido o
    20220007520AF, veio o 20220006273AN). Só sobe o PDF cujo texto traz o número pedido."""
    try:
        with pdfplumber.open(io.BytesIO(pdf)) as documento:
            texto = "\n".join(pagina.extract_text() or "" for pagina in documento.pages[:2])
    except Exception:
        return False
    return auto in re.sub(r"[^0-9A-Z]", "", texto.upper())


def autos_com_pdf(jsonl_path: Path) -> list[str]:
    """Autos com PDF citados nas decisões publicadas."""
    autos: set[str] = set()
    with jsonl_path.open(encoding="utf-8") as fh:
        for linha in fh:
            if not linha.strip():
                continue
            for auto in json.loads(linha).get("autos") or []:
                if isinstance(auto, dict) and auto.get("pdf_encontrado") and chave_do_auto(auto.get("numero")):
                    autos.add(chave_do_auto(auto.get("numero")))
    return sorted(autos)


def gravar_manifesto(path: Path, manifesto: dict, autos: dict[str, str]) -> None:
    manifesto["autos"] = dict(sorted(autos.items()))
    manifesto["total"] = len(autos)
    manifesto["modo"] = "drive"
    manifesto["gerado_em"] = _now_iso()
    # Compacto, como o site sempre usou: o navegador baixa a lista inteira.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(manifesto, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--token-envio", default="token_envio.json", help="Token com escopo drive.file.")
    parser.add_argument("--max", type=int, default=0, help="Sobe só N autos (teste).")
    parser.add_argument("--workers", type=int, default=8, help="Autos baixados e enviados ao mesmo tempo.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    manifesto_path = no_site(MANIFESTO)
    manifesto = _read_json(manifesto_path)
    lista: dict[str, str] = dict(manifesto.get("autos") or {})
    faltam = [auto for auto in autos_com_pdf(no_site(JSONL)) if auto not in lista]
    print(f"PDFs de autos no Drive: {len(lista)} | autos do acervo sem PDF no Drive: {len(faltam)}")
    if not faltam:
        return 0

    token = Path(args.token_envio)
    envio = servico_de_envio(token)
    if envio is None:
        print("Sem token de envio: os autos novos ficam sem PDF no Drive (o link cai no SIF).")
        return 1
    raiz = pasta_de_envio(envio)
    subpastas = {
        item["name"]: item["id"] for item in _iter_children(envio, raiz) if item.get("mimeType") == FOLDER_MIME
    }
    pasta = _subpasta(envio, raiz, SUBPASTA, subpastas)

    # Retomada: o que já subiu numa rodada anterior só entra na lista.
    ja_enviados = {
        item["name"].rsplit(".", 1)[0].upper(): item["id"]
        for item in _iter_children(envio, pasta)
        if item.get("mimeType") != FOLDER_MIME
    }
    retomados = [auto for auto in faltam if auto in ja_enviados]
    for auto in retomados:
        lista[auto] = ja_enviados[auto]
    faltam = [auto for auto in faltam if auto not in lista]
    if args.max:
        faltam = faltam[: args.max]
    print(f"Já na pasta do app: {len(retomados)} | a baixar e enviar: {len(faltam)}")
    if not faltam:
        gravar_manifesto(manifesto_path, manifesto, lista)
        return 0

    local = threading.local()  # o cliente do Drive não é seguro entre threads: um por thread

    def servico():
        if getattr(local, "envio", None) is None:
            local.envio = servico_de_envio(token)
        return local.envio

    fonte = carregar_fonte()
    fonte.entrar()

    def guardar(auto: str) -> str | None:
        pdf = _retry(lambda: fonte.pdf_do_auto(auto), what=f"SIF {auto}", tentativas=TENTATIVAS)
        if not pdf:
            return None
        if not numero_confere(pdf, auto):
            raise PdfDeOutroAuto("o PDF devolvido pelo SIF é de outro auto; não foi enviado")
        corpo = {"name": f"{auto}.pdf", "parents": [pasta]}
        media = MediaInMemoryUpload(pdf, mimetype="application/pdf", resumable=False)
        criado = _retry(
            lambda: servico().files().create(body=corpo, media_body=media, fields="id").execute(),
            what=f"Enviar {auto}.pdf",
            tentativas=TENTATIVAS,
        )
        return str(criado["id"])

    enviados = sem_pdf = falhas = 0
    outro_auto: list[str] = []
    inicio = time.time()
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futuros = {pool.submit(guardar, auto): auto for auto in faltam}
            for feito, futuro in enumerate(as_completed(futuros), start=1):
                auto = futuros[futuro]
                try:
                    file_id = futuro.result()
                except PdfDeOutroAuto as exc:
                    outro_auto.append(auto)
                    print(f"[aviso] auto {auto}: {exc}", flush=True)
                    continue
                except Exception as exc:
                    falhas += 1
                    print(f"[aviso] auto {auto} não guardado: {exc!r} (tenta de novo na próxima rodada)", flush=True)
                    continue
                if file_id is None:
                    sem_pdf += 1
                    continue
                lista[auto] = file_id
                enviados += 1
                if feito % SALVAR_A_CADA == 0:
                    gravar_manifesto(manifesto_path, manifesto, lista)
                    gasto = time.time() - inicio
                    print(f"[autos] {feito}/{len(faltam)} | enviados {enviados} | {gasto:.0f} s", flush=True)
    finally:
        if hasattr(fonte, "fechar"):
            fonte.fechar()
        gravar_manifesto(manifesto_path, manifesto, lista)

    print(f"Autos enviados ao Drive : {enviados}")
    print(f"Sem PDF na fonte        : {sem_pdf}")
    print(f"PDF de outro auto       : {len(outro_auto)} {' '.join(outro_auto[:10])}".rstrip())
    print(f"Falhas                  : {falhas}")
    print(f"PDFs de autos no Drive  : {len(lista)}")
    return 1 if falhas or sem_pdf or outro_auto else 0


if __name__ == "__main__":
    raise SystemExit(main())
