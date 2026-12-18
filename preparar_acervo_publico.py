#!/usr/bin/env python3
"""
Cria um acervo bruto sem duplicar votos por ato e gera um índice de busca.

Entrada principal: pipeline_cache.db, preenchido pelo pipeline
baixar_e_organizar_por_ato.py. Para cada arquivo descoberto no Drive, este
script baixa uma cópia única em votos_brutos/<instancia>/, extrai o texto do
voto, consulta todos os autos citados no SIF legado (fonte_autos.py) e salva:

  - indice_busca.db: SQLite com FTS5 para busca textual.
  - site_data/votos.jsonl: um registro JSON por voto, pronto para alimentar
    um site público/estático.

O voto é indexado uma vez, mas pode ter vários autos, cada auto com autuado,
infração, dispositivo legal transgredido e lei. Auto que o índice já conhece não
é consultado de novo. A decisão que cita autos, mas nenhum deles está no SIF
legado, fica de fora do acervo (vai para os pulados).
"""

from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sqlite3
import threading
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pdfplumber

from baixar_e_organizar_por_ato import (
    _DECISAO_RE,
    AUTO_RE,
    TIPO_MIME,
    CacheDB,
    DownloadItem,
    _do_download,
    _extract_assunto,
    _extract_protocolo,
    _extrair_texto,
    _fname_para,
    _iter,
    _load_creds,
    _new_service,
    _resolve,
    _retry,
    _san,
    _unique,
    is_1a,
    is_2a,
    motivo_documento_de_sessao_nao_decisao,
)
from caminhos import no_site
from fonte_autos import ErroFonteAutos, FonteDeAutos, carregar_fonte

MARCO_DEFAULT = "marco_atualizacao.json"
# Motivo antigo (antes de buscar no SIF novo): essas decisões são reprocessadas uma vez.
MOTIVO_FORA_DO_LEGADO = "autos fora do SIF legado"
MOTIVO_SEM_PDF = "autos sem PDF no SIF (nem no legado nem no novo)"
TENTATIVAS_SIF = 4  # por auto, com pausas de 2, 4 e 8 s; depois a decisão fica para a próxima rodada
PUBLIC_DRIVE_FIELDS = (
    "drive_file_id_publico",
    "drive_view_url",
    "drive_preview_url",
)


@dataclass
class AutoInfo:
    numero: str
    idn: str
    tipo: str
    autuado: str = ""
    infracao: str = ""
    dispositivo_legal_transgredido: str = ""
    local_constatacao: str = ""
    lei: str = ""
    pdf_encontrado: bool = False


@dataclass
class VotoRecord:
    file_id: str
    nome_arquivo: str
    instancia: str
    decisao_instancia: str
    caminho_bruto: str
    protocolo: str
    assunto: str
    texto: str
    autos: list[AutoInfo]


@dataclass
class ProcessResult:
    status: str
    file_id: str
    nome_arquivo: str
    record: VotoRecord | None = None
    motivo: str = ""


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


def _processed_ids_from_marco(marco: dict) -> set[str]:
    processed = marco.get("processed_file_ids", {})
    ids: set[str] = set()
    if isinstance(processed, dict):
        for value in processed.values():
            if isinstance(value, list):
                ids.update(str(item) for item in value if item)
    elif isinstance(processed, list):
        ids.update(str(item) for item in processed if item)
    return ids


# O JSONL é público: o nome do autuado sai dos autos e é trocado por esta marca no
# texto. Nomes curtos ficam de fora para não mascarar palavras comuns.
AUTUADO_MASCARA = "[AUTUADO]"
AUTUADO_MIN_CHARS = 5


def _sem_acento(ch: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c)).casefold()


# O SIF grava os nomes sem acento ("PARTICIPACOES") e o voto às vezes com acento
# ("PARTICIPAÇÕES"): cada letra casa com as variantes acentuadas dela.
_VARIANTES_LETRA: dict[str, str] = {}
for _codigo in range(0x41, 0x250):
    _ch = chr(_codigo)
    if _ch.isalpha() and len(_sem_acento(_ch)) == 1:
        _VARIANTES_LETRA[_sem_acento(_ch)] = _VARIANTES_LETRA.get(_sem_acento(_ch), "") + _ch


def _padrao_nome(nome: str) -> str:
    def letra(ch: str) -> str:
        variantes = _VARIANTES_LETRA.get(_sem_acento(ch)) if ch.isalpha() else None
        return f"[{re.escape(variantes)}]" if variantes else re.escape(ch)

    # Entre as palavras, qualquer pontuação: "S/A" casa com "S.A." e "LTDA. - EPP" com
    # "LTDA - EPP". Onde o nome tem espaço, exige ao menos um separador; onde tem só
    # pontuação ("INFRA-ESTRUTURA"), aceita também as palavras coladas.
    partes = re.split(r"([\W_]+)", nome.strip())
    padrao = ""
    for i, parte in enumerate(partes):
        if i % 2 == 0:
            padrao += "".join(letra(ch) for ch in parte)
        elif partes[i - 1] and partes[i + 1]:
            padrao += r"[\W_]+" if re.search(r"\s", parte) else r"[\W_]*"
    return r"(?<!\w)" + padrao + r"(?!\w)"


def _mascara_autuados(nomes: Iterable[str]) -> re.Pattern | None:
    """Regex que acha os autuados no texto, sem diferenciar caixa, acento e espaços."""
    variantes: set[str] = set()
    for nome in nomes:
        nome = " ".join((nome or "").split())
        # "FULANO DE TAL 11127445685": o voto costuma citar só o nome, sem o CPF.
        sem_documento = re.sub(r"[\s\d./-]+$", "", nome)
        variantes.update(v for v in (nome, sem_documento) if len(v) >= AUTUADO_MIN_CHARS)
    if not variantes:
        return None
    # Mais longo primeiro: "X LTDA - ME" antes de "X LTDA".
    ordem = sorted(variantes, key=len, reverse=True)
    return re.compile("|".join(_padrao_nome(v) for v in ordem), re.IGNORECASE)


def _payload_publico(payload: dict) -> dict:
    """Tira o autuado dos autos e mascara o nome dele nos campos de texto."""
    nomes = [auto.pop("autuado", "") for auto in payload.get("autos", [])]
    mascara = _mascara_autuados(nomes)
    if mascara:
        # O SIF às vezes põe o nome do estabelecimento no local da constatação.
        alvos = [(payload, ("nome_arquivo", "assunto", "texto"))]
        alvos += [(auto, ("infracao", "local_constatacao")) for auto in payload.get("autos", [])]
        for registro, campos in alvos:
            for campo in campos:
                if registro.get(campo):
                    registro[campo] = mascara.sub(AUTUADO_MASCARA, registro[campo])
    return payload


def _public_links_by_file_id(path: Path) -> dict[str, dict[str, str]]:
    links: dict[str, dict[str, str]] = {}
    if not path.exists():
        return links
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                record = json.loads(line)
                file_id = record.get("file_id")
                if not file_id:
                    continue
                payload = {field: record[field] for field in PUBLIC_DRIVE_FIELDS if record.get(field)}
                if payload:
                    links[str(file_id)] = payload
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[jsonl] não foi possível reaproveitar links públicos: {exc}", flush=True)
    return links


def _jsonl_stats(path: Path) -> dict[str, int]:
    stats = {"registros": 0, "com_link_publico": 0}
    if not path.exists():
        return stats
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                stats["registros"] += 1
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("drive_view_url") or record.get("drive_preview_url"):
                    stats["com_link_publico"] += 1
    except OSError as exc:
        print(f"[jsonl] não foi possível contar {path}: {exc}", flush=True)
    return stats


def _count_files(root: Path) -> int:
    if not root.exists():
        return 0
    return sum(1 for path in root.rglob("*") if path.is_file())


def _cache_file_count(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        con = sqlite3.connect(path)
        try:
            return int(con.execute("SELECT COUNT(*) FROM arquivos").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def _parse_iso_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _drive_modified_query_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _drive_metadata(service, file_id: str, memo: dict[str, dict]) -> dict:
    if file_id not in memo:
        memo[file_id] = _retry(
            lambda: (
                service.files()
                .get(
                    fileId=file_id,
                    fields="id,name,mimeType,size,parents,modifiedTime,shortcutDetails",
                    supportsAllDrives=True,
                )
                .execute()
            ),
            what=f"Drive metadados {file_id}",
        )
    return memo[file_id]


def _scope_for_parents(
    service,
    parent_ids: Iterable[str],
    roots: dict[str, dict[str, str]],
    metadata: dict[str, dict],
) -> tuple[dict[str, str], list[str]] | None:
    """Encontra uma pasta-raiz conhecida e o caminho relativo até o arquivo."""
    queue: list[tuple[str, tuple[str, ...]]] = [(parent_id, ()) for parent_id in parent_ids]
    visited: set[str] = set()
    while queue:
        folder_id, child_to_parent = queue.pop(0)
        if folder_id in visited:
            continue
        visited.add(folder_id)

        known = roots.get(folder_id)
        if known:
            return known, list(reversed(child_to_parent))

        folder = _drive_metadata(service, folder_id, metadata)
        name = folder.get("name", folder_id)
        instancia = ""
        if is_1a(name):
            instancia = "1a_instancia"
        elif is_2a(name):
            instancia = "2a_instancia"
        if instancia:
            root = {"id": folder_id, "name": name, "instancia": instancia}
            roots[folder_id] = root
            return root, list(reversed(child_to_parent))

        next_path = (*child_to_parent, _san(name))
        queue.extend((parent_id, next_path) for parent_id in folder.get("parents", []))
    return None


def _latest_incremental_start(explicit: str, cache: CacheDB, marco: dict) -> datetime:
    if explicit:
        return _parse_iso_datetime(explicit)

    # Depois do primeiro scan, esta é a única data que representa de fato uma
    # consulta ao Drive. O marco pode ser regravado mais tarde só para atualizar
    # links públicos; usá-lo abriria uma janela capaz de perder arquivos.
    last_scan = cache.get_meta("last_public_drive_scan_at")
    checkpoint = last_scan or str(marco.get("updated_at") or "")
    if not checkpoint:
        raise ValueError("Não há data de retomada. Informe --desde ou faça a indexação completa primeiro.")
    # Uma pequena sobreposição protege contra arquivos gravados exatamente na
    # virada entre duas consultas. O file_id continua garantindo deduplicação.
    return _parse_iso_datetime(checkpoint) - timedelta(minutes=5)


def buscar_atualizacoes_drive(
    *,
    cache: CacheDB,
    token_path: Path,
    output_dir: Path,
    marco: dict,
    desde: str = "",
) -> dict[str, int | str]:
    """Atualiza o cache consultando somente itens alterados desde o último marco."""
    service = _new_service(token_path)
    started_at = datetime.now(UTC)
    since = _latest_incremental_start(desde, cache, marco)
    allowed_mimes = set(TIPO_MIME.values())
    shortcut_mime = "application/vnd.google-apps.shortcut"
    mime_query = " or ".join(f"mimeType='{mime}'" for mime in sorted(allowed_mimes | {shortcut_mime}))
    query = f"trashed=false and modifiedTime > '{_drive_modified_query_time(since)}' and ({mime_query})"

    roots = {folder["id"]: folder for folder in cache.indexed_folders()}
    if not roots:
        raise ValueError("O cache não contém pastas-raiz. Rode baixar_e_organizar_por_ato.py uma vez.")
    known = {item.file_id: item for item in cache.load_arquivos()}
    planned = {item.destination for item in known.values()}
    metadata: dict[str, dict] = {}
    handled: set[str] = set()
    stats = {
        "consultados": 0,
        "novos": 0,
        "alterados": 0,
        "revisoes_iguais": 0,
        "fora_escopo": 0,
    }

    print(
        f"Drive incremental desde {_drive_modified_query_time(since)} (somente metadados)...",
        flush=True,
    )
    for raw in _iter(
        service,
        query,
        "id,name,mimeType,size,parents,modifiedTime,shortcutDetails",
    ):
        stats["consultados"] += 1
        resolved = _resolve(raw)
        file_id = resolved.get("id")
        mime_type = resolved.get("mimeType")
        if not file_id or mime_type not in allowed_mimes or file_id in handled:
            continue

        source = raw
        if raw.get("mimeType") == shortcut_mime:
            target = _drive_metadata(service, file_id, metadata)
            source = {
                **target,
                "name": raw.get("name") or target.get("name") or file_id,
                "parents": raw.get("parents", []),
                "modifiedTime": max(raw.get("modifiedTime", ""), target.get("modifiedTime", "")),
            }

        modified_time = source.get("modifiedTime")
        if modified_time and cache.get_drive_revision(file_id) == modified_time:
            handled.add(file_id)
            stats["revisoes_iguais"] += 1
            continue

        existing = known.get(file_id)
        filename = _fname_para(_san(source.get("name", file_id)), mime_type)
        if existing:
            item = DownloadItem(
                file_id,
                filename,
                source.get("size"),
                existing.destination,
                existing.instancia,
            )
            reason = "modified"
        else:
            scope = _scope_for_parents(service, raw.get("parents", []), roots, metadata)
            if not scope:
                stats["fora_escopo"] += 1
                continue
            root, relative_dirs = scope
            root_dir = output_dir / root["instancia"] / f"{_san(root['name'])} - {root['id'][:8]}"
            destination = root_dir.joinpath(*relative_dirs, filename)
            destination = _unique(destination, planned)
            planned.add(destination)
            item = DownloadItem(
                file_id,
                filename,
                source.get("size"),
                destination,
                root["instancia"],
            )
            cache.mark_folder_indexed(root, root["instancia"])
            reason = "new"

        cache.upsert_arquivo(item)
        cache.mark_public_update(file_id, reason, modified_time)
        known[file_id] = item
        handled.add(file_id)
        stats["novos" if reason == "new" else "alterados"] += 1

    scan_time = _drive_modified_query_time(started_at)
    cache.set_meta("last_public_drive_scan_at", scan_time)
    stats["desde"] = _drive_modified_query_time(since)
    print(
        "Drive incremental: "
        f"{stats['novos']} novos, {stats['alterados']} alterados, "
        f"{stats['revisoes_iguais']} revisões já processadas, "
        f"{stats['fora_escopo']} fora do acervo.",
        flush=True,
    )
    return stats


def _norm_label(value: str) -> str:
    import unicodedata

    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def _clean_value(value: str) -> str:
    value = re.sub(r"\s+", " ", value or "").strip(" :-")
    words = value.split()
    if len(words) >= 2 and len(words) % 2 == 0:
        half = len(words) // 2
        if words[:half] == words[half:]:
            value = " ".join(words[:half])
    return value


def _cell_value(cell: str, label: str) -> str:
    if not cell:
        return ""
    lines = [ln.strip() for ln in str(cell).splitlines() if ln.strip()]
    if not lines:
        return ""
    label_norm = _norm_label(label)
    first_norm = _norm_label(lines[0])
    if label_norm not in first_norm:
        return ""
    if len(lines) > 1:
        return _clean_value(" ".join(lines[1:]))
    if ":" in lines[0]:
        return _clean_value(lines[0].split(":", 1)[1])
    return ""


def _extract_from_tables(pdf: pdfplumber.PDF) -> dict[str, str]:
    fields = {
        "autuado": "",
        "infracao": "",
        "dispositivo_legal_transgredido": "",
        "local_constatacao": "",
    }
    labels = {
        "autuado": "NOME RAZAO SOCIAL OU PESSOA FISICA",
        "infracao": "ATO OU FATO CONSTITUTIVO DA INFRACAO",
        "dispositivo_legal_transgredido": "DISPOSITIVO LEGAL TRANSGREDIDO",
        "local_constatacao": "LOCAL DA CONSTATACAO DA INFRACAO ENDERECO COMPLETO",
    }

    for page in pdf.pages:
        for table in page.extract_tables() or []:
            for row in table or []:
                local = ""
                bairro = ""
                for cell in row or []:
                    if not cell:
                        continue
                    for key, label in labels.items():
                        if fields[key]:
                            continue
                        value = _cell_value(cell, label)
                        if value:
                            if key == "local_constatacao":
                                local = value
                            else:
                                fields[key] = value
                    if local and not bairro:
                        bairro = _cell_value(cell, "BAIRRO")
                if local and not fields["local_constatacao"]:
                    fields["local_constatacao"] = f"{local} - {bairro}" if bairro and bairro not in local else local
    return fields


def _regex_field(text: str, label: str, stop_labels: Iterable[str]) -> str:
    stop = "|".join(stop_labels)
    pattern = re.compile(
        rf"{label}\s*:?\s*(.+?)(?=\n\s*(?:{stop})\s*:|\n\s*\d{{2}}\s+-|\Z)",
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(text)
    return _clean_value(match.group(1)) if match else ""


def _extract_from_text(text: str) -> dict[str, str]:
    return {
        "autuado": _regex_field(
            text,
            r"NOME\s*\(RAZ[ÃA]O\s+SOCIAL\s+OU\s+PESSOA\s+F[ÍI]SICA\)",
            ["NOME FANTASIA", "CNPJ/CPF", "CPF/CNPJ", "DML", "ATIVIDADE EXERCIDA"],
        ),
        "infracao": _regex_field(
            text,
            r"ATO\s+OU\s+FATO\s+CONSTITUTIVO\s+DA\s+INFRA[ÇC][ÃA]O",
            ["DESCRI[ÇC][ÃA]O COMPLEMENTAR", "DISPOSITIVO LEGAL TRANSGREDIDO"],
        ),
        "dispositivo_legal_transgredido": _regex_field(
            text,
            r"DISPOSITIVO\s+LEGAL\s+TRANSGREDIDO",
            [
                "DATA DE VISTORIA",
                "DADOS DO VE[ÍI]CULO",
                "PELO PRESENTE",
                "PRAZO PARA CUMPRIMENTO",
                "LOCAL DA CONSTATA[ÇC][ÃA]O",
            ],
        ),
        "local_constatacao": _regex_field(
            text,
            r"LOCAL\s+DA\s+CONSTATA[ÇC][ÃA]O\s+DA\s+INFRA[ÇC][ÃA]O\s*\(ENDERE[ÇC]O\s+COMPLETO\)",
            [
                "PENALIDADE",
                "VALOR BASE",
                "DETALHAMENTO DA MULTA",
                "NA REINCID[ÊE]NCIA",
            ],
        ),
    }


# ---------- PDF do SIF novo (autos criados depois da migração) ----------
# Duas colunas e nenhuma tabela: cada rótulo ("NOME/RAZÃO SOCIAL:") tem o valor logo abaixo, e
# outro rótulo pode dividir a mesma linha. O valor de um campo é o recorte entre o seu rótulo, o
# rótulo vizinho à direita e o próximo rótulo (ou cabeçalho de seção, "03 - TERMOS ...") abaixo.
_ROTULO_NOVO = r"(?<![\wÀ-ú])[A-ZÀ-ÚÇ][A-ZÀ-ÚÇ0-9º()/$ .-]{2,}:"
_SECAO_NOVO = r"\b\d\d - [A-ZÀ-ÚÇ]"
# Rótulo de cada campo; varia com o tipo de documento (AI/AN, AT de interdição, AE de embargo, RO).
_CAMPOS_NOVO = {
    "autuado": re.compile(r"NOME/RAZÃO SOCIAL:"),
    "infracao": re.compile(r"(DESCRIÇÃO DA INFRAÇÃO|ATO OU FATO CONSTITUTIVO D[AO] [A-ZÀ-ÚÇ ]+):"),
    "local_constatacao": re.compile(r"LOCAL D[AE] (CONSTATAÇÃO|EXECUÇÃO):"),
    "dispositivo_legal_transgredido": re.compile(r"DISPOSITIVO LEGAL TRANSGREDIDO:"),
}
# Parágrafo sem rótulo que o AT/AN põe logo abaixo do dispositivo: não faz parte dele.
_FIM_DISPOSITIVO = re.compile(r"\s*PELO PRESENTE\b.*", re.IGNORECASE | re.DOTALL)
# Relatório de orientação (RO): o assunto vem numa seção, não num rótulo.
_MOTIVO_RO = re.compile(r"^\d\d - MOTIVO DA VISTORIA\s*\n(.+?)(?:\n\d\d - |\Z)", re.MULTILINE | re.DOTALL)


def _eh_pdf_novo(pdf) -> bool:
    return any(page.search("NOME/RAZÃO SOCIAL:") for page in pdf.pages[:1])


def _extract_pdf_novo(pdf) -> dict[str, str]:
    """Campos do PDF do SIF novo, em maiúsculas como os do legado."""
    fields = dict.fromkeys(_CAMPOS_NOVO, "")
    for page in pdf.pages:
        rotulos = page.search(_ROTULO_NOVO, regex=True)
        # As colunas são as posições onde começam pelo menos dois rótulos (esquerda e direita).
        inicios = sorted({round(r["x0"]) for r in rotulos})
        colunas = [x for x in inicios if sum(abs(r["x0"] - x) < 3 for r in rotulos) >= 2]
        if not colunas:
            continue
        rotulos = [r for r in rotulos if any(abs(r["x0"] - x) < 3 for x in colunas)]
        # Cabeçalho de seção só na margem: "Lei 4253/85 - Art." no meio de um valor não conta.
        secoes = [s for s in page.search(_SECAO_NOVO, regex=True) if s["x0"] < colunas[0] + 5]
        for campo, nome in _CAMPOS_NOVO.items():
            if fields[campo]:
                continue
            alvo = next((r for r in rotulos if nome.fullmatch(r["text"].strip())), None)
            if alvo is None:
                continue
            vizinhos = [r["x0"] for r in rotulos if abs(r["top"] - alvo["top"]) < 3 and r["x0"] > alvo["x1"]]
            direita = min(vizinhos, default=page.width) - 1
            abaixo = [
                r["top"]
                for r in rotulos + secoes
                if r["top"] > alvo["bottom"] + 1 and r["x0"] < direita and r["x1"] > alvo["x0"]
            ]
            fundo = min(abaixo, default=page.height)
            if fundo - alvo["bottom"] < 2:
                continue
            recorte = page.crop((max(alvo["x0"] - 1, 0), alvo["bottom"] + 0.5, direita, fundo - 0.5))
            valor = recorte.extract_text() or ""
            if campo == "dispositivo_legal_transgredido":
                valor = _FIM_DISPOSITIVO.sub("", valor)
            fields[campo] = re.sub(r"\s+", " ", valor).strip(" ,").upper()
    if not fields["infracao"]:
        texto = "\n".join(page.extract_text() or "" for page in pdf.pages)
        motivo = _MOTIVO_RO.search(texto)
        if motivo:
            fields["infracao"] = re.sub(r"\s+", " ", motivo.group(1)).strip().upper()
    return fields


def _first_lei(dispositivo: str) -> str:
    match = re.search(r"\bLEI\s+\d+[\./]\d+\b", dispositivo or "", re.IGNORECASE)
    return re.sub(r"\s+", " ", match.group(0).upper()).strip() if match else ""


def _parse_auto_pdf(content: bytes) -> AutoInfo:
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        if _eh_pdf_novo(pdf):
            fields = _extract_pdf_novo(pdf)
        else:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            fields = _extract_from_tables(pdf)
            fallback = _extract_from_text(text)
            for key, value in fallback.items():
                fields[key] = fields[key] or value

    dispositivo = fields["dispositivo_legal_transgredido"]
    return AutoInfo(
        numero="",
        idn="",
        tipo="",
        autuado=fields["autuado"],
        infracao=fields["infracao"],
        dispositivo_legal_transgredido=dispositivo,
        local_constatacao=fields["local_constatacao"],
        lei=_first_lei(dispositivo),
        pdf_encontrado=True,
    )


class IndexStore:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        self._setup()

    def _setup(self) -> None:
        with self.con:
            self.con.executescript(
                """
                CREATE TABLE IF NOT EXISTS votos (
                    file_id            TEXT PRIMARY KEY,
                    nome_arquivo       TEXT NOT NULL,
                    instancia          TEXT NOT NULL,
                    decisao_instancia  TEXT NOT NULL,
                    caminho_bruto      TEXT NOT NULL,
                    protocolo          TEXT,
                    assunto            TEXT,
                    texto              TEXT,
                    indexed_at         REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS autos (
                    voto_file_id                    TEXT NOT NULL,
                    numero                          TEXT NOT NULL,
                    idn                             TEXT NOT NULL,
                    tipo                            TEXT NOT NULL,
                    autuado                         TEXT,
                    infracao                        TEXT,
                    dispositivo_legal_transgredido  TEXT,
                    local_constatacao               TEXT,
                    lei                             TEXT,
                    pdf_encontrado                  INTEGER NOT NULL,
                    PRIMARY KEY (voto_file_id, numero)
                );

                CREATE TABLE IF NOT EXISTS auto_cache (
                    numero                          TEXT PRIMARY KEY,
                    idn                             TEXT NOT NULL,
                    tipo                            TEXT NOT NULL,
                    autuado                         TEXT,
                    infracao                        TEXT,
                    dispositivo_legal_transgredido  TEXT,
                    local_constatacao               TEXT,
                    lei                             TEXT,
                    pdf_encontrado                  INTEGER NOT NULL,
                    updated_at                      REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skips (
                    file_id       TEXT PRIMARY KEY,
                    nome_arquivo  TEXT NOT NULL,
                    motivo        TEXT NOT NULL,
                    updated_at    REAL NOT NULL
                );

                -- Decisões que falharam (SIF ou Drive fora do ar etc.) depois das novas tentativas:
                -- ficam fora de votos/skips e são tentadas de novo na próxima rodada.
                CREATE TABLE IF NOT EXISTS pendencias (
                    file_id       TEXT PRIMARY KEY,
                    nome_arquivo  TEXT NOT NULL,
                    erro          TEXT NOT NULL,
                    tentativas    INTEGER NOT NULL,
                    primeira_vez  REAL NOT NULL,
                    updated_at    REAL NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS votos_fts USING fts5(
                    file_id UNINDEXED,
                    nome_arquivo,
                    decisao_instancia,
                    protocolo,
                    assunto,
                    texto,
                    autos_texto,
                    tokenize = 'unicode61 remove_diacritics 2'
                );
                """
            )
            self._ensure_column("autos", "local_constatacao", "TEXT")
            self._ensure_column("auto_cache", "local_constatacao", "TEXT")

    def _ensure_column(self, table: str, column: str, column_type: str) -> None:
        columns = {row[1] for row in self.con.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in columns:
            self.con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")

    def get_auto(self, numero: str) -> AutoInfo | None:
        """O auto já consultado: do cache de autos ou, na falta, de uma decisão já indexada."""
        with self._lock:
            row = self.con.execute(
                """
                SELECT numero, idn, tipo, autuado, infracao,
                       dispositivo_legal_transgredido, local_constatacao,
                       lei, pdf_encontrado
                  FROM auto_cache
                 WHERE numero = ?
                """,
                (numero,),
            ).fetchone()
            if not row or not row[8]:
                # O cache de autos não volta quando o índice é restaurado do JSONL, mas os autos
                # das decisões voltam. A 2ª instância costuma citar o auto da 1ª.
                row = (
                    self.con.execute(
                        """
                        SELECT numero, idn, tipo, autuado, infracao,
                               dispositivo_legal_transgredido, local_constatacao,
                               lei, pdf_encontrado
                          FROM autos
                         WHERE numero = ? AND pdf_encontrado = 1
                         ORDER BY autuado <> '' DESC, infracao <> '' DESC
                         LIMIT 1
                        """,
                        (numero,),
                    ).fetchone()
                    or row
                )
        if not row:
            return None
        return AutoInfo(
            numero=row[0],
            idn=row[1],
            tipo=row[2],
            autuado=row[3] or "",
            infracao=row[4] or "",
            dispositivo_legal_transgredido=row[5] or "",
            local_constatacao=row[6] or "",
            lei=row[7] or "",
            pdf_encontrado=bool(row[8]),
        )

    def save_auto(self, info: AutoInfo) -> None:
        with self._lock, self.con:
            self.con.execute(
                """
                INSERT OR REPLACE INTO auto_cache
                (numero, idn, tipo, autuado, infracao,
                 dispositivo_legal_transgredido, local_constatacao,
                 lei, pdf_encontrado, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    info.numero,
                    info.idn,
                    info.tipo,
                    info.autuado,
                    info.infracao,
                    info.dispositivo_legal_transgredido,
                    info.local_constatacao,
                    info.lei,
                    1 if info.pdf_encontrado else 0,
                    time.time(),
                ),
            )

    def save_pendencia(self, file_id: str, nome_arquivo: str, erro: str) -> int:
        """Guarda a falha para a próxima rodada; devolve quantas vezes essa decisão já falhou."""
        agora = time.time()
        with self._lock, self.con:
            self.con.execute(
                """
                INSERT INTO pendencias VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(file_id) DO UPDATE SET
                    nome_arquivo = excluded.nome_arquivo, erro = excluded.erro,
                    tentativas = tentativas + 1, updated_at = excluded.updated_at
                """,
                (file_id, nome_arquivo, erro[:500], agora, agora),
            )
            return int(
                self.con.execute("SELECT tentativas FROM pendencias WHERE file_id = ?", (file_id,)).fetchone()[0]
            )

    def pendencias(self) -> list[tuple[str, str, str, int]]:
        with self._lock:
            return self.con.execute(
                "SELECT file_id, nome_arquivo, erro, tentativas FROM pendencias ORDER BY updated_at"
            ).fetchall()

    def skip_ids(self, motivo: str) -> set[str]:
        with self._lock:
            return {row[0] for row in self.con.execute("SELECT file_id FROM skips WHERE motivo = ?", (motivo,))}

    def save_skip(self, file_id: str, nome_arquivo: str, motivo: str) -> None:
        with self._lock, self.con:
            self.con.execute("DELETE FROM pendencias WHERE file_id = ?", (file_id,))
            self.con.execute("DELETE FROM autos WHERE voto_file_id = ?", (file_id,))
            self.con.execute("DELETE FROM votos WHERE file_id = ?", (file_id,))
            self.con.execute("DELETE FROM votos_fts WHERE file_id = ?", (file_id,))
            self.con.execute(
                "INSERT OR REPLACE INTO skips VALUES (?, ?, ?, ?)",
                (file_id, nome_arquivo, motivo, time.time()),
            )

    def processed_file_ids(self) -> set[str]:
        with self._lock:
            ids = {row[0] for row in self.con.execute("SELECT file_id FROM votos").fetchall()}
            ids.update(row[0] for row in self.con.execute("SELECT file_id FROM skips").fetchall())
        return ids

    def processed_file_ids_by_kind(self) -> dict[str, list[str]]:
        with self._lock:
            votos = [row[0] for row in self.con.execute("SELECT file_id FROM votos ORDER BY file_id").fetchall()]
            skips = [row[0] for row in self.con.execute("SELECT file_id FROM skips ORDER BY file_id").fetchall()]
        return {"votos": votos, "skips": skips}

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {
                "votos_indexados": int(self.con.execute("SELECT COUNT(*) FROM votos").fetchone()[0]),
                "autos": int(self.con.execute("SELECT COUNT(*) FROM autos").fetchone()[0]),
                "autos_cache": int(self.con.execute("SELECT COUNT(*) FROM auto_cache").fetchone()[0]),
                "pulados": int(self.con.execute("SELECT COUNT(*) FROM skips").fetchone()[0]),
            }

    def save_voto(self, record: VotoRecord) -> None:
        autos_texto = "\n".join(
            " ".join(
                part
                for part in (
                    auto.numero,
                    auto.autuado,
                    auto.infracao,
                    auto.dispositivo_legal_transgredido,
                    auto.local_constatacao,
                    auto.lei,
                )
                if part
            )
            for auto in record.autos
        )
        with self._lock, self.con:
            self.con.execute("DELETE FROM autos WHERE voto_file_id = ?", (record.file_id,))
            self.con.execute("DELETE FROM votos WHERE file_id = ?", (record.file_id,))
            self.con.execute("DELETE FROM votos_fts WHERE file_id = ?", (record.file_id,))
            self.con.execute(
                """
                INSERT INTO votos
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.file_id,
                    record.nome_arquivo,
                    record.instancia,
                    record.decisao_instancia,
                    record.caminho_bruto,
                    record.protocolo,
                    record.assunto,
                    record.texto,
                    time.time(),
                ),
            )
            self.con.executemany(
                """
                INSERT INTO autos
                (voto_file_id, numero, idn, tipo, autuado, infracao,
                 dispositivo_legal_transgredido, local_constatacao, lei,
                 pdf_encontrado)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        record.file_id,
                        auto.numero,
                        auto.idn,
                        auto.tipo,
                        auto.autuado,
                        auto.infracao,
                        auto.dispositivo_legal_transgredido,
                        auto.local_constatacao,
                        auto.lei,
                        1 if auto.pdf_encontrado else 0,
                    )
                    for auto in record.autos
                ],
            )
            self.con.execute(
                """
                INSERT INTO votos_fts
                (file_id, nome_arquivo, decisao_instancia, protocolo, assunto, texto, autos_texto)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.file_id,
                    record.nome_arquivo,
                    record.decisao_instancia,
                    record.protocolo,
                    record.assunto,
                    record.texto,
                    autos_texto,
                ),
            )
            self.con.execute("DELETE FROM skips WHERE file_id = ?", (record.file_id,))
            self.con.execute("DELETE FROM pendencias WHERE file_id = ?", (record.file_id,))

    def import_jsonl_missing(self, path: Path) -> int:
        """Restaura no SQLite registros versionados sem substituir os locais."""
        if not path.exists():
            return 0
        with self._lock:
            existing = {row[0] for row in self.con.execute("SELECT file_id FROM votos")}
        imported = 0
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                payload = json.loads(line)
                file_id = str(payload.get("file_id") or "")
                if not file_id or file_id in existing:
                    continue
                autos = [
                    AutoInfo(
                        numero=str(auto.get("numero") or ""),
                        idn=str(auto.get("idn") or ""),
                        tipo=str(auto.get("tipo") or ""),
                        autuado=str(auto.get("autuado") or ""),
                        infracao=str(auto.get("infracao") or ""),
                        dispositivo_legal_transgredido=str(auto.get("dispositivo_legal_transgredido") or ""),
                        local_constatacao=str(auto.get("local_constatacao") or ""),
                        lei=str(auto.get("lei") or ""),
                        pdf_encontrado=bool(auto.get("pdf_encontrado")),
                    )
                    for auto in payload.get("autos", [])
                    if isinstance(auto, dict)
                ]
                self.save_voto(
                    VotoRecord(
                        file_id=file_id,
                        nome_arquivo=str(payload.get("nome_arquivo") or file_id),
                        instancia=str(payload.get("instancia") or ""),
                        decisao_instancia=str(payload.get("decisao_instancia") or "Decisão"),
                        caminho_bruto=str(payload.get("caminho_bruto") or ""),
                        protocolo=str(payload.get("protocolo") or ""),
                        assunto=str(payload.get("assunto") or ""),
                        texto=str(payload.get("texto") or ""),
                        autos=autos,
                    )
                )
                existing.add(file_id)
                imported += 1
        return imported

    def export_jsonl(self, path: Path, include_text: bool = True) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        public_links = _public_links_by_file_id(path)
        count = 0
        with self._lock:
            votos = self.con.execute(
                """
                SELECT file_id, nome_arquivo, instancia, decisao_instancia,
                       protocolo, assunto, texto
                  FROM votos
                 ORDER BY decisao_instancia, nome_arquivo
                """
            ).fetchall()
            with tmp.open("w", encoding="utf-8") as fh:
                for row in votos:
                    autos = self.con.execute(
                        """
                        SELECT numero, idn, tipo, autuado, infracao,
                               dispositivo_legal_transgredido, local_constatacao,
                               lei, pdf_encontrado
                          FROM autos
                         WHERE voto_file_id = ?
                         ORDER BY numero
                        """,
                        (row[0],),
                    ).fetchall()
                    payload = {
                        "file_id": row[0],
                        "nome_arquivo": row[1],
                        "instancia": row[2],
                        "decisao_instancia": row[3],
                        # caminho_bruto fica só no SQLite: é um caminho desta máquina.
                        "protocolo": row[4] or "",
                        "assunto": row[5] or "",
                        "autos": [
                            asdict(
                                AutoInfo(
                                    numero=a[0],
                                    idn=a[1],
                                    tipo=a[2],
                                    autuado=a[3] or "",
                                    infracao=a[4] or "",
                                    dispositivo_legal_transgredido=a[5] or "",
                                    local_constatacao=a[6] or "",
                                    lei=a[7] or "",
                                    pdf_encontrado=bool(a[8]),
                                )
                            )
                            for a in autos
                        ],
                    }
                    if include_text:
                        payload["texto"] = row[6] or ""
                    payload.update(public_links.get(row[0], {}))
                    payload = _payload_publico(payload)
                    fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
                    count += 1
        tmp.replace(path)
        return count

    def close(self) -> None:
        with self._lock:
            self.con.close()


class AutoClient:
    def __init__(self, store: IndexStore, rate: float, fonte: FonteDeAutos | None = None):
        self.store = store
        self.fonte = fonte or carregar_fonte()
        self._throttle_lock = threading.Lock()
        self._last = 0.0
        self._interval = 1.0 / max(rate, 0.1)

    def _throttle(self) -> None:
        with self._throttle_lock:
            wait = self._interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def consultar_auto(self, idn: str, tipo: str, refresh: bool = False) -> AutoInfo:
        numero = f"{idn}{tipo}"
        if not refresh:
            cached = self.store.get_auto(numero)
            # Auto que não tinha PDF pode aparecer depois (no legado ou no SIF novo): consulta de novo.
            if cached and cached.pdf_encontrado:
                return cached

        def attempt() -> AutoInfo:
            self._throttle()
            conteudo = self.fonte.pdf_do_auto(numero)
            if conteudo is None:  # nem no legado nem no SIF novo
                return AutoInfo(numero=numero, idn=idn, tipo=tipo)
            info = _parse_auto_pdf(conteudo)
            info.numero = numero
            info.idn = idn
            info.tipo = tipo
            return info

        info = _retry(attempt, what=f"SIF {numero}", tentativas=TENTATIVAS_SIF)
        self.store.save_auto(info)
        return info


class DriveDownloader:
    def __init__(self, token_path: Path):
        self.token_path = token_path
        self._local = threading.local()

    def service(self):
        if not getattr(self._local, "service", None):
            self._local.service = _new_service(self.token_path)
        return self._local.service

    def ensure_file(self, original: DownloadItem, raw_item: DownloadItem, force: bool = False) -> str:
        if not force and _raw_exists(raw_item.destination, raw_item.file_size):
            return "exists"
        if not force and original.destination.exists():
            raw_item.destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original.destination, raw_item.destination)
            return "copied"
        _do_download(self.service(), raw_item)
        return "downloaded"


def _raw_exists(path: Path, size: str | None) -> bool:
    if not path.exists():
        return False
    if not size:
        return path.stat().st_size > 0
    try:
        return path.stat().st_size == int(size)
    except (OSError, ValueError):
        return path.stat().st_size > 0


def _raw_item(item: DownloadItem, raw_dir: Path) -> DownloadItem:
    ext = item.destination.suffix or Path(item.file_name).suffix
    stem = _san(Path(item.file_name).stem)[:140]
    filename = f"{stem} - {item.file_id[:8]}{ext}"
    destination = raw_dir / item.instancia / filename
    return DownloadItem(item.file_id, item.file_name, item.file_size, destination, item.instancia)


def _decisao_instancia(instancia: str) -> str:
    if instancia.startswith("1"):
        return "Decisão de 1ª instância"
    if instancia.startswith("2"):
        return "Decisão de 2ª instância"
    return "Decisão"


def _autos_unicos(texto: str) -> list[tuple[str, str]]:
    seen: set[str] = set()
    autos: list[tuple[str, str]] = []
    for idn, tipo in AUTO_RE.findall(texto):
        numero = f"{idn}{tipo}"
        if numero in seen:
            continue
        seen.add(numero)
        autos.append((idn, tipo))
    return autos


def autos_sem_pdf(autos: list[AutoInfo]) -> bool:
    """A decisão cita autos, mas o SIF (legado ou novo) não devolveu o PDF de nenhum: ela fica de fora."""
    return bool(autos) and not any(auto.pdf_encontrado for auto in autos)


def process_item(
    item: DownloadItem,
    raw_dir: Path,
    downloader: DriveDownloader,
    autos: AutoClient,
    refresh_autos: bool,
    remover_nao_decisoes: bool,
    force_download: bool = False,
) -> ProcessResult:
    raw_item = _raw_item(item, raw_dir)
    downloader.ensure_file(item, raw_item, force=force_download)

    texto = _extrair_texto(raw_item)
    if texto is None:
        return ProcessResult("skip", item.file_id, item.file_name, motivo="texto nao extraido")

    motivo = motivo_documento_de_sessao_nao_decisao(item.file_name, texto)
    if motivo:
        if remover_nao_decisoes:
            raw_item.destination.unlink(missing_ok=True)
        return ProcessResult("skip", item.file_id, item.file_name, motivo=motivo)

    if not _DECISAO_RE.search(texto):
        if remover_nao_decisoes:
            raw_item.destination.unlink(missing_ok=True)
        return ProcessResult("skip", item.file_id, item.file_name, motivo="sem dispositivo da decisao")

    assunto = _extract_assunto(texto)
    auto_infos = [autos.consultar_auto(idn, tipo, refresh=refresh_autos) for idn, tipo in _autos_unicos(assunto)]
    if autos_sem_pdf(auto_infos):
        return ProcessResult("skip", item.file_id, item.file_name, motivo=MOTIVO_SEM_PDF)
    record = VotoRecord(
        file_id=item.file_id,
        nome_arquivo=item.file_name,
        instancia=item.instancia,
        decisao_instancia=_decisao_instancia(item.instancia),
        caminho_bruto=str(raw_item.destination),
        protocolo=_extract_protocolo(item.file_name, texto),
        assunto=assunto,
        texto=texto,
        autos=auto_infos,
    )
    return ProcessResult("ok", item.file_id, item.file_name, record=record)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cria votos_brutos e índice enriquecido para o site público.")
    parser.add_argument("--cache", default="pipeline_cache.db")
    parser.add_argument("--credentials", default="credentials.json")
    parser.add_argument("--token", default="token.json")
    parser.add_argument("--votos-brutos", default="votos_brutos")
    parser.add_argument("--indice", default="indice_busca.db")
    parser.add_argument("--jsonl", default="site_data/votos.jsonl")
    parser.add_argument("--marco", default=MARCO_DEFAULT)
    parser.add_argument("--drive-output", default="votos_relatores_pdfs")
    parser.add_argument("--instancia", choices=["1", "2", "ambas"], default="ambas")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--sif-rate", type=float, default=5.0)
    parser.add_argument(
        "--progress-interval",
        type=float,
        default=15.0,
        help="Intervalo, em segundos, entre resumos de progresso.",
    )
    parser.add_argument(
        "--quiet-items",
        action="store_true",
        help="Não imprime uma linha por arquivo; mostra apenas resumos de progresso.",
    )
    parser.add_argument("--limit", type=int, default=0, help="Processa só N arquivos, para teste.")
    parser.add_argument(
        "--file-id",
        action="append",
        default=[],
        help="Processa apenas o(s) file_id(s) informado(s). Pode repetir.",
    )
    parser.add_argument(
        "--refresh-autos",
        action="store_true",
        help="Ignora os autos já guardados no índice e consulta todos de novo no SIF.",
    )
    parser.add_argument(
        "--manter-nao-decisoes",
        action="store_true",
        help="Mantém em votos_brutos arquivos que não forem decisões.",
    )
    parser.add_argument(
        "--json-sem-texto",
        action="store_true",
        help="Exporta JSONL sem o texto integral do voto.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Apaga o índice SQLite atual antes de reprocessar os arquivos selecionados.",
    )
    parser.add_argument(
        "--continuar",
        action="store_true",
        help="Também usa votos/skips do índice SQLite atual para retomar.",
    )
    parser.add_argument(
        "--ignorar-marco",
        action="store_true",
        help="Não usa o arquivo de marco para pular file_ids nesta execução.",
    )
    parser.add_argument(
        "--buscar-novos",
        action="store_true",
        help=("Consulta no Drive só arquivos novos/alterados desde o último marco, sem refazer o índice completo."),
    )
    parser.add_argument(
        "--desde",
        default="",
        help=(
            "Data ISO inicial para --buscar-novos. Por padrão usa o último scan incremental ou marco_atualizacao.json."
        ),
    )
    parser.add_argument(
        "--so-exportar",
        action="store_true",
        help="Só regrava o JSONL a partir do índice SQLite, sem Drive nem SIF.",
    )
    return parser.parse_args()


def _filtrar_items(items: list[DownloadItem], args: argparse.Namespace) -> list[DownloadItem]:
    if args.instancia != "ambas":
        prefix = "1" if args.instancia == "1" else "2"
        items = [item for item in items if item.instancia.startswith(prefix)]
    if args.file_id:
        wanted = set(args.file_id)
        items = [item for item in items if item.file_id in wanted]
    if args.limit > 0:
        items = items[: args.limit]
    return items


def _build_marco(
    *,
    store: IndexStore,
    existing: dict,
    cache_path: Path,
    votos_brutos_path: Path,
    indice_path: Path,
    jsonl_path: Path,
    args: argparse.Namespace,
) -> dict:
    ids_by_kind = store.processed_file_ids_by_kind()
    # O SQLite é local e ignorado pelo Git. Una sempre seus IDs com o marco
    # versionado; IDs presentes no SQLite prevalecem para permitir transições
    # voto -> skip (ou o inverso) após uma alteração no Drive.
    current_votos = set(ids_by_kind["votos"])
    current_skips = set(ids_by_kind["skips"])
    current_ids = current_votos | current_skips
    previous = existing.get("processed_file_ids", {})
    previous_votos: set[str] = set()
    previous_skips: set[str] = set()
    if isinstance(previous, dict):
        previous_votos = {str(item) for item in previous.get("votos", []) if item}
        previous_skips = {str(item) for item in previous.get("skips", []) if item}
    ids_by_kind = {
        "votos": sorted(current_votos | (previous_votos - current_ids)),
        "skips": sorted(current_skips | (previous_skips - current_ids)),
    }

    jsonl = _jsonl_stats(jsonl_path)
    counts = store.counts()
    previous_counts = existing.get("counts") or {}
    if isinstance(previous_counts, dict):
        for key in ("votos_indexados", "autos", "autos_cache", "pulados"):
            if counts.get(key) == 0 and previous_counts.get(key):
                counts[key] = int(previous_counts[key])
    counts["votos_indexados"] = len(ids_by_kind["votos"])
    counts["pulados"] = len(ids_by_kind["skips"])
    counts.update(
        {
            "jsonl_registros": jsonl["registros"],
            "jsonl_com_link_publico": jsonl["com_link_publico"],
            "votos_brutos_arquivos": _count_files(votos_brutos_path),
            "arquivos_cache": _cache_file_count(cache_path),
            "processados_no_marco": len(ids_by_kind["votos"]) + len(ids_by_kind["skips"]),
        }
    )

    public_drive = dict(existing.get("public_drive") or {})
    if jsonl["registros"]:
        public_drive["matched"] = jsonl["com_link_publico"]
        public_drive["missing"] = jsonl["registros"] - jsonl["com_link_publico"]
    if public_drive.get("folder_id") is None:
        public_drive.pop("folder_id", None)

    return {
        "schema": 1,
        "updated_at": _now_iso(),
        "last_writer": "preparar_acervo_publico.py",
        "description": (
            "Marco versionado de retomada do acervo público. "
            "IDs em processed_file_ids são pulados nas próximas execuções, "
            "salvo com --rebuild ou --ignorar-marco."
        ),
        "paths": {
            "cache": args.cache,
            "indice": args.indice,
            "jsonl": args.jsonl,
            "votos_brutos": args.votos_brutos,
        },
        "counts": counts,
        "public_drive": public_drive,
        "processed_file_ids": ids_by_kind,
    }


def main() -> int:
    args = parse_args()
    base = Path.cwd()

    def resolve(value):
        return Path(value) if Path(value).is_absolute() else base / value

    cache_path = resolve(args.cache)
    if not cache_path.exists():
        print(f"Cache não encontrado: {cache_path}")
        print("Rode primeiro baixar_e_organizar_por_ato.py para preencher o índice do Drive.")
        return 2

    indice_path = resolve(args.indice)
    if args.so_exportar:
        store = IndexStore(indice_path)
        exported = store.export_jsonl(no_site(args.jsonl), include_text=not args.json_sem_texto)
        store.close()
        print(f"JSONL regravado com {exported} registros a partir de {indice_path}.")
        return 0

    _load_creds(resolve(args.credentials), resolve(args.token))

    if args.rebuild:
        for suffix in ("", "-wal", "-shm"):
            indice_path.with_name(indice_path.name + suffix).unlink(missing_ok=True)

    store = IndexStore(indice_path)
    cache = CacheDB(cache_path)
    marco_path = no_site(args.marco)
    marco = {} if args.ignorar_marco else _read_json(marco_path)
    if args.buscar_novos:
        try:
            buscar_atualizacoes_drive(
                cache=cache,
                token_path=resolve(args.token),
                output_dir=resolve(args.drive_output),
                marco=marco,
                desde=args.desde,
            )
        except Exception as exc:
            store.close()
            print(f"Não foi possível buscar atualizações: {exc}")
            return 2

    jsonl_path = no_site(args.jsonl)
    if not args.rebuild:
        imported = store.import_jsonl_missing(jsonl_path)
        if imported:
            print(f"Índice SQLite restaurado com {imported} registros do JSONL versionado.")

    pending_updates = cache.pending_public_updates()
    pendentes_antes = store.pendencias()
    if pendentes_antes:
        print(f"Pendências de rodadas anteriores (tentadas de novo agora): {len(pendentes_antes)}")
    items = _filtrar_items(cache.load_arquivos(), args)
    total_geral = len(items)
    already_done = 0
    if not args.rebuild and not args.refresh_autos:
        processed_ids: set[str] = set()
        marco_ids = set()
        db_ids = set()
        if not args.ignorar_marco:
            marco_ids = _processed_ids_from_marco(marco)
            processed_ids.update(marco_ids)
        if args.continuar:
            db_ids = store.processed_file_ids()
            processed_ids.update(db_ids)
        # Puladas antes de existir a busca no SIF novo: agora podem entrar no acervo.
        refazer = store.skip_ids(MOTIVO_FORA_DO_LEGADO)
        if refazer:
            print(f"Reprocessando {len(refazer)} decisões puladas por '{MOTIVO_FORA_DO_LEGADO}' (agora há o SIF novo).")
        before = len(items)
        items = [
            item
            for item in items
            if item.file_id not in processed_ids or item.file_id in pending_updates or item.file_id in refazer
        ]
        already_done = before - len(items)
        if already_done:
            sources = []
            if marco_ids:
                sources.append(f"marco {len(marco_ids)}")
            if db_ids:
                sources.append(f"SQLite {len(db_ids)}")
            origem = " + ".join(sources) if sources else "retomada"
            print(f"Retomada: {already_done} arquivos já varridos serão pulados ({origem}).")
    if not items:
        if store.counts()["votos_indexados"] == 0 and jsonl_path.exists():
            exported = _jsonl_stats(jsonl_path)["registros"]
            print("Índice SQLite sem votos; JSONL existente foi mantido para não apagar o índice estático.")
        else:
            exported = store.export_jsonl(jsonl_path, include_text=not args.json_sem_texto)
        marco_payload = _build_marco(
            store=store,
            existing=marco,
            cache_path=cache_path,
            votos_brutos_path=resolve(args.votos_brutos),
            indice_path=indice_path,
            jsonl_path=jsonl_path,
            args=args,
        )
        _write_json_atomic(marco_path, marco_payload)
        store.close()
        print(f"Nenhum arquivo novo para processar. JSONL atualizado com {exported} registros.")
        print(f"Marco atualizado      : {marco_path}")
        return 0
    downloader = DriveDownloader(resolve(args.token))
    try:
        auto_client = AutoClient(store, rate=args.sif_rate)
        # Login uma vez, antes de começar: sem ele toda consulta falharia, item a item.
        auto_client.fonte.entrar()
    except ErroFonteAutos as exc:
        store.close()
        print(exc)
        return 2

    print(f"Arquivos selecionados : {len(items)}")
    print(f"Votos brutos          : {resolve(args.votos_brutos)}")
    print(f"Índice SQLite         : {resolve(args.indice)}")
    print(f"JSONL                 : {no_site(args.jsonl)}")
    print(f"Workers               : {args.workers}")
    print()

    ok = 0
    skipped = 0
    errors = 0
    started = time.time()
    last_progress = 0.0

    def print_progress(force: bool = False) -> None:
        nonlocal last_progress
        now = time.time()
        if not force and now - last_progress < max(args.progress_interval, 1.0):
            return
        processed = ok + skipped + errors
        overall_processed = already_done + processed
        elapsed = max(now - started, 0.001)
        rate_min = processed / elapsed * 60
        remaining = max(len(items) - processed, 0)
        eta_min = remaining / rate_min if rate_min > 0 else 0.0
        pct = overall_processed / total_geral * 100
        print(
            f"[progresso] varridos {overall_processed}/{total_geral} ({pct:.1f}%) | "
            f"rodada {processed}/{len(items)} | "
            f"indexados {ok} | pulados {skipped} | pendentes {errors} | "
            f"{rate_min:.1f} arq/min | ETA {eta_min:.1f} min",
            flush=True,
        )
        last_progress = now

    print_progress(force=True)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {
            pool.submit(
                process_item,
                item,
                resolve(args.votos_brutos),
                downloader,
                auto_client,
                args.refresh_autos,
                not args.manter_nao_decisoes,
                pending_updates.get(item.file_id) == "modified",
            ): item
            for item in items
        }
        for index, future in enumerate(as_completed(futures), start=1):
            try:
                result = future.result()
            except Exception as exc:
                # Já passou pelas novas tentativas: fica pendente e volta na próxima rodada, sem
                # derrubar a publicação do que deu certo.
                item = futures[future]
                vezes = store.save_pendencia(item.file_id, item.file_name, f"{type(exc).__name__}: {exc}")
                errors += 1
                print(
                    f"[pendente] {item.file_name}: {exc!r} (falhou {vezes}x; tenta de novo na próxima rodada)",
                    flush=True,
                )
                continue

            if result.status == "ok" and result.record:
                store.save_voto(result.record)
                cache.clear_public_update(result.file_id)
                ok += 1
                auto_count = len(result.record.autos)
                if not args.quiet_items:
                    print(
                        f"[{index}/{len(items)}] ok: {result.nome_arquivo} "
                        f"({auto_count} auto{'s' if auto_count != 1 else ''})",
                        flush=True,
                    )
            else:
                store.save_skip(result.file_id, result.nome_arquivo, result.motivo)
                cache.clear_public_update(result.file_id)
                skipped += 1
                if not args.quiet_items:
                    print(
                        f"[{index}/{len(items)}] pula: {result.nome_arquivo} ({result.motivo})",
                        flush=True,
                    )
            print_progress()

    exported = store.export_jsonl(no_site(args.jsonl), include_text=not args.json_sem_texto)
    marco_payload = _build_marco(
        store=store,
        existing=marco,
        cache_path=cache_path,
        votos_brutos_path=resolve(args.votos_brutos),
        indice_path=indice_path,
        jsonl_path=no_site(args.jsonl),
        args=args,
    )
    _write_json_atomic(marco_path, marco_payload)
    store.close()

    elapsed = time.time() - started
    print()
    print("Concluído.")
    print(f"Votos indexados       : {ok}")
    print(f"Pulados               : {skipped}")
    print(f"Pendentes             : {errors} (tentados de novo na próxima rodada)")
    print(f"Registros no JSONL    : {exported}")
    print(f"Marco atualizado      : {marco_path}")
    print(f"Tempo                 : {elapsed / 60:.1f} min")
    print_progress(force=True)
    # Pendências não são falha da rodada: ficam guardadas no índice e voltam na próxima.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
