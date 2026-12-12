#!/usr/bin/env python3
"""
Atualiza site_data/votos.jsonl com links de preview/abertura da pasta pública
votos_brutos no Google Drive.

O índice original guarda o file_id do Drive de origem. Quando os arquivos são
copiados/enviados para uma nova pasta pública, eles ganham outros IDs. Este
script lista a pasta pública, casa os arquivos pelo nome gerado em
votos_brutos/<instancia>/ e grava drive_preview_url/drive_view_url no JSONL.

Com um token de envio (token_envio.json), antes de casar ele sobe a cópia bruta de
cada decisão publicada que ainda não tem link, na subpasta da instância e com o
mesmo nome. A cópia que faltar aqui é baixada de novo do Drive de origem. Sem esse
token, ou com ele vencido, só avisa.

O envio usa o escopo drive.file, o único de escrita que o Google libera para um app
sem verificação: com ele o app só enxerga o que ele mesmo criou. Por isso as
decisões novas vão para uma pasta do próprio app (PASTA_ENVIO, na raiz do Drive,
aberta para leitura a quem tiver o link), e os links casam com as duas pastas: a
pública antiga, montada à mão, e a do app.

    python3 atualizar_links_drive_publico.py <pasta>                    # envia e casa
    python3 atualizar_links_drive_publico.py <pasta> --sem-envio        # só casa
    python3 atualizar_links_drive_publico.py <pasta> --autorizar-envio  # cria o token
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from baixar_e_organizar_por_ato import (
    FOLDER_MIME,
    DownloadItem,
    _do_download,
    _load_creds,
    _new_service,
    _retry,
)
from caminhos import no_site

MARCO_DEFAULT = "marco_atualizacao.json"
ESCOPOS_ENVIO = ["https://www.googleapis.com/auth/drive.file"]
PASTA_ENVIO = "votos_brutos_site"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[marco] não foi possível ler {path}: {exc}", flush=True)
        return {}
    return data if isinstance(data, dict) else {}


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    tmp.replace(path)


def _iter_children(service, folder_id: str):
    page_token = None
    while True:
        response = (
            service.files()
            .list(
                q=f"'{folder_id}' in parents and trashed=false",
                fields="nextPageToken,files(id,name,mimeType,size)",
                pageSize=1000,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        yield from response.get("files", [])
        page_token = response.get("nextPageToken")
        if not page_token:
            break


def listar_arquivos(service, root_folder_id: str) -> dict[str, list[dict]]:
    by_name: dict[str, list[dict]] = defaultdict(list)
    stack = [root_folder_id]
    folders = 0
    files = 0
    while stack:
        folder_id = stack.pop()
        folders += 1
        for item in _iter_children(service, folder_id):
            if item.get("mimeType") == FOLDER_MIME:
                stack.append(item["id"])
                continue
            by_name[item["name"]].append(item)
            files += 1
        if folders % 25 == 0:
            print(f"Pastas lidas: {folders} | arquivos: {files}", flush=True)
    print(f"Drive público: {folders} pastas | {files} arquivos", flush=True)
    return by_name


def _drive_view_url(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{quote(file_id, safe='')}/view"


def _drive_preview_url(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{quote(file_id, safe='')}/preview"


def _relativo(caminho: str) -> Path:
    """Parte do caminho depois de votos_brutos/ (instância/arquivo): o índice guarda o caminho
    absoluto da máquina que baixou, que muda de uma pasta (ou de um computador) para outra."""
    partes = Path(caminho or "").parts
    if "votos_brutos" in partes:
        return Path(*partes[len(partes) - partes[::-1].index("votos_brutos") :])
    return Path(Path(caminho or "").name)


def _caminhos_locais(indice_path: Path) -> dict[str, Path]:
    """file_id -> caminho relativo em votos_brutos/ (instância/arquivo), lido do índice SQLite local.

    O JSONL publicado não traz mais caminho_bruto (é um caminho desta máquina).
    """
    if not indice_path.exists():
        print(f"[aviso] índice não encontrado: {indice_path}", flush=True)
        return {}
    con = sqlite3.connect(f"file:{indice_path}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT file_id, caminho_bruto FROM votos").fetchall()
    finally:
        con.close()
    return {file_id: _relativo(caminho) for file_id, caminho in rows}


def autorizar_envio(credentials: Path, token: Path) -> None:
    """Abre o navegador para autorizar o envio à pasta pública e grava o token de escrita."""
    flow = InstalledAppFlow.from_client_secrets_file(str(credentials), ESCOPOS_ENVIO)
    conteudo = flow.run_local_server(port=0).to_json()
    token.touch(mode=0o600)
    token.chmod(0o600)
    token.write_text(conteudo, encoding="utf-8")
    print(f"Token de envio gravado em {token}.", flush=True)


def servico_de_envio(token: Path):
    """Drive com escrita para subir o que falta à pasta pública, ou None (só avisa) sem token válido."""
    if not token.exists():
        print(f"[aviso] {token.name} ausente: decisões sem link público não são enviadas.", flush=True)
        return None
    credenciais = Credentials.from_authorized_user_file(str(token), ESCOPOS_ENVIO)
    if not credenciais.valid:
        try:
            credenciais.refresh(Request())
        except RefreshError as exc:
            print(
                f"[aviso] {token.name} não renovou ({exc.args[0] if exc.args else exc}); nada é enviado. "
                "Autorize de novo: python3 atualizar_links_drive_publico.py <pasta> --autorizar-envio",
                flush=True,
            )
            return None
        token.write_text(credenciais.to_json(), encoding="utf-8")
    return build("drive", "v3", credentials=credenciais, cache_discovery=False)


def pasta_de_envio(envio) -> str:
    """ID da pasta pública do app (PASTA_ENVIO); cria na primeira vez, com leitura para quem tem o link.

    Com drive.file a busca só enxerga pastas criadas pelo próprio app, então outra pasta com o mesmo
    nome no Drive não atrapalha.
    """
    busca = f"name = '{PASTA_ENVIO}' and mimeType = '{FOLDER_MIME}' and trashed = false"
    achadas = envio.files().list(q=busca, fields="files(id)", spaces="drive").execute().get("files", [])
    if achadas:
        return achadas[0]["id"]
    corpo = {
        "name": PASTA_ENVIO,
        "mimeType": FOLDER_MIME,
        "description": "Cópias públicas das decisões do acervo, enviadas pelo jurisprudencia-extrator.",
    }
    criada = _retry(lambda: envio.files().create(body=corpo, fields="id").execute(), what=f"Criar pasta {PASTA_ENVIO}")
    leitura_publica = {"type": "anyone", "role": "reader"}
    _retry(
        lambda: envio.permissions().create(fileId=criada["id"], body=leitura_publica, fields="id").execute(),
        what=f"Abrir {PASTA_ENVIO} para leitura",
    )
    print(f"Pasta pública do app criada: {PASTA_ENVIO} ({criada['id']})", flush=True)
    return criada["id"]


def _subpasta(envio, pai: str, nome: str, subpastas: dict[str, str]) -> str:
    if nome not in subpastas:
        corpo = {"name": nome, "mimeType": FOLDER_MIME, "parents": [pai]}
        criada = _retry(
            lambda: envio.files().create(body=corpo, fields="id", supportsAllDrives=True).execute(),
            what=f"Criar pasta {nome}",
        )
        subpastas[nome] = criada["id"]
    return subpastas[nome]


def _enviar_um(envio, leitura, file_id: str, local: Path, pai: str) -> dict:
    """Sobe um arquivo para a pasta pai; antes, baixa de novo da origem a cópia que faltar."""
    if not local.is_file():
        item = DownloadItem(file_id, local.name, None, local, local.parent.name)
        _retry(lambda: _do_download(leitura, item), what=f"Baixar de novo {local.name}")
    corpo = {"name": local.name, "parents": [pai]}
    return _retry(
        lambda: (
            envio.files()
            .create(
                body=corpo,
                media_body=MediaFileUpload(str(local), resumable=True),
                fields="id,name,mimeType,size",
                supportsAllDrives=True,
            )
            .execute()
        ),
        what=f"Enviar {local.name}",
    )


def enviar_faltantes(
    envio,
    leitura,
    folder_id: str,
    jsonl_path: Path,
    by_name: dict[str, list[dict]],
    caminhos: dict[str, Path],
    pasta_local: Path,
) -> tuple[int, int]:
    """Sobe para folder_id (a pasta do app) as cópias brutas das decisões do JSONL ainda sem link.

    Cada arquivo vai para a subpasta da instância (criada se faltar) com o nome que tem em
    votos_brutos/, e entra em by_name, para o casamento que vem depois. A cópia que faltar em
    pasta_local é baixada de novo do Drive de origem (leitura) pelo file_id do registro.
    Devolve (enviados, falhas); uma falha não interrompe os demais.
    """
    subpastas = {
        item["name"]: item["id"] for item in _iter_children(envio, folder_id) if item.get("mimeType") == FOLDER_MIME
    }
    enviados = falhas = 0
    with jsonl_path.open(encoding="utf-8") as fh:
        registros = [json.loads(linha) for linha in fh if linha.strip()]
    for record in registros:
        file_id = record.get("file_id", "")
        relativo = caminhos.get(file_id)
        if relativo is None or not relativo.name or relativo.name in by_name:
            continue
        try:
            pai = folder_id
            if len(relativo.parts) > 1:
                pai = _subpasta(envio, folder_id, relativo.parts[0], subpastas)
            criado = _enviar_um(envio, leitura, file_id, pasta_local / relativo, pai)
        except (HttpError, OSError) as exc:
            falhas += 1
            print(f"[aviso] não enviado ({file_id[:8]}): {type(exc).__name__}", flush=True)
            continue
        by_name[relativo.name].append(criado)
        enviados += 1
        if enviados % 100 == 0:
            print(f"Enviados à pasta pública: {enviados}", flush=True)
    print(f"Enviados à pasta pública: {enviados} | falhas: {falhas}", flush=True)
    return enviados, falhas


def atualizar_jsonl(
    jsonl_path: Path, by_name: dict[str, list[dict]], nomes_locais: dict[str, str]
) -> tuple[int, int, int]:
    tmp = jsonl_path.with_suffix(jsonl_path.suffix + ".part")
    total = 0
    matched = 0
    duplicates = 0

    with jsonl_path.open(encoding="utf-8") as src, tmp.open("w", encoding="utf-8") as dst:
        for line in src:
            if not line.strip():
                continue
            total += 1
            record = json.loads(line)
            caminho = record.pop("caminho_bruto", "")
            local_name = nomes_locais.get(record.get("file_id", "")) or Path(caminho).name
            matches = by_name.get(local_name, [])
            if matches:
                if len(matches) > 1:
                    duplicates += 1
                drive_id = matches[0]["id"]
                record["drive_file_id_publico"] = drive_id
                record["drive_view_url"] = _drive_view_url(drive_id)
                record["drive_preview_url"] = _drive_preview_url(drive_id)
                matched += 1
            dst.write(json.dumps(record, ensure_ascii=False) + "\n")
            if total % 1000 == 0:
                print(f"JSONL: {total} registros | links públicos: {matched}", flush=True)

    tmp.replace(jsonl_path)
    return total, matched, duplicates


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Atualiza links públicos do Drive no JSONL do site.")
    parser.add_argument("folder_id", help="ID da pasta pública votos_brutos no Google Drive.")
    parser.add_argument("--jsonl", default="site_data/votos.jsonl")
    parser.add_argument("--marco", default=MARCO_DEFAULT)
    parser.add_argument("--indice", default="indice_busca.db")
    parser.add_argument("--credentials", default="credentials.json")
    parser.add_argument("--token", default="token.json")
    parser.add_argument("--token-envio", default="token_envio.json", help="Token de envio (drive.file).")
    parser.add_argument("--votos-brutos", default="votos_brutos", help="Cópias brutas locais.")
    parser.add_argument("--sem-envio", action="store_true", help="Só casa os links, sem enviar nada.")
    parser.add_argument("--autorizar-envio", action="store_true", help="Cria o token de envio e sai.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    jsonl_path = no_site(args.jsonl)
    if not jsonl_path.exists():
        print(f"JSONL não encontrado: {jsonl_path}")
        return 2

    if args.autorizar_envio:
        autorizar_envio(Path(args.credentials), Path(args.token_envio))
        return 0

    marco_path = no_site(args.marco)
    marco = _read_json(marco_path)
    # Pasta do app já conhecida (marco): lida mesmo quando o envio está desligado nesta rodada.
    pasta_app = (marco.get("public_drive") or {}).get("envio_folder_id")

    _load_creds(Path(args.credentials), Path(args.token))
    service = _new_service(Path(args.token))
    envio = None if args.sem_envio else servico_de_envio(Path(args.token_envio))
    if envio is not None:
        pasta_app = pasta_de_envio(envio)
    by_name = listar_arquivos(service, args.folder_id)
    if pasta_app:
        for nome, itens in listar_arquivos(service, pasta_app).items():
            by_name[nome].extend(itens)
    caminhos = _caminhos_locais(Path(args.indice))
    if envio is not None:
        enviar_faltantes(envio, service, pasta_app, jsonl_path, by_name, caminhos, Path(args.votos_brutos))
    nomes = {file_id: relativo.name for file_id, relativo in caminhos.items()}
    total, matched, duplicates = atualizar_jsonl(jsonl_path, by_name, nomes)

    missing = total - matched
    counts = dict(marco.get("counts") or {})
    counts["jsonl_registros"] = total
    counts["jsonl_com_link_publico"] = matched
    marco.update(
        {
            "schema": marco.get("schema", 1),
            "updated_at": _now_iso(),
            "last_writer": "atualizar_links_drive_publico.py",
            "public_drive": {
                "folder_id": args.folder_id,
                "envio_folder_id": pasta_app,
                "matched": matched,
                "missing": missing,
                "duplicate_names": duplicates,
            },
            "counts": counts,
        }
    )
    if "description" not in marco:
        marco["description"] = (
            "Marco versionado de retomada do acervo público. "
            "IDs em processed_file_ids são pulados nas próximas execuções, "
            "salvo com --rebuild ou --ignorar-marco."
        )
    _write_json_atomic(marco_path, marco)

    print()
    print("Concluído.")
    print(f"Registros JSONL       : {total}")
    print(f"Com link público      : {matched}")
    print(f"Sem correspondência   : {missing}")
    print(f"Nomes duplicados      : {duplicates}")
    print(f"Marco atualizado      : {marco_path}")
    return 0 if missing == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
