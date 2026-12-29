# jurisprudencia-extrator

[![CI](https://github.com/sauliiin/jurisprudencia-extrator/actions/workflows/ci.yml/badge.svg)](https://github.com/sauliiin/jurisprudencia-extrator/actions/workflows/ci.yml)

Pipeline de dados que transforma as decisões das Juntas Integradas de Julgamento Fiscal de Belo
Horizonte, espalhadas em milhares de arquivos no Google Drive, num acervo pesquisável: lê cada
voto, descarta o que não é decisão, consulta os autos de infração citados, organiza tudo por lei e
infração e publica um índice JSONL com o nome do autuado mascarado.

O site de busca, a API e o agente que usam esse índice estão em
[jurisprudencia-juntas](https://github.com/sauliiin/jurisprudencia-juntas).

## Em números

| | |
| --- | --- |
| Arquivos varridos no Drive | ~22,2 mil (PDF, Word, Google Docs) |
| Decisões indexadas | 12.178 |
| Documentos descartados (atas, pautas, não-decisões) | ~10 mil |
| Autos de infração relacionados | ~14,7 mil |
| Pareceres indexados | 314 |
| Normas divididas em artigos | 22 |

## Como funciona

```mermaid
flowchart LR
    D[(Google Drive)] -->|metadados alterados<br>desde a última rodada| I[Indexação]
    I -->|fila| B[Download]
    B -->|fila| L[Leitura do texto<br>PDF · Word · Docs · OCR]
    L --> F{É decisão?}
    F -- não --> P[Pulados]
    F -- sim --> A[Autos citados]
    A --> S[(Fonte de autos)]
    S -->|lei, infração,<br>dispositivo, local| O[Organização<br>LEI / ATO]
    A --> M[Máscara do autuado]
    M --> J[votos.jsonl público]
    O --> C[pdfs_por_lei_e_ato/]
```

1. **Indexação incremental.** Pergunta ao Drive só pelos arquivos alterados desde a última rodada
   (`modifiedTime`, com 5 minutos de sobreposição e deduplicação por arquivo e revisão): só o
   que mudou é baixado e lido de novo.
2. **Download e leitura.** PDF com `pdfplumber`, Google Docs exportado como texto, `.docx` com
   `docx2txt`, `.doc` e planilhas pelo LibreOffice em modo headless e, nos pareceres
   escaneados, OCR com `tesseract`.
3. **Filtro.** Atas, pautas, controles de votação e documentos sem `DISPOSITIVO DA DECISÃO` saem
   antes de qualquer consulta externa.
4. **Autos de infração.** Para cada auto citado no assunto da decisão, busca o PDF na fonte de
   autos e extrai a lei, a infração, o dispositivo transgredido, o local e o autuado com o pacote
   [`autos_pbh`](autos_pbh/README.md), que lê os dois formatos do SIF. A decisão é copiada para `pdfs_por_lei_e_ato/<instância>/<LEI>/<ATO>/`.
5. **Publicação.** Sobe à pasta pública do Drive a cópia de cada decisão nova e grava
   `site_data/votos.jsonl`, `pareceres.jsonl` e `legislacao.jsonl` na pasta do site, com o link
   público do PDF.

## Destaques técnicos

- **Três estágios em paralelo ligados por filas** (indexação, download, organização), com número
  de workers por estágio, rate limit global nas consultas de autos e limite de conversões
  simultâneas do LibreOffice.
- **Resiliência:** retry com backoff exponencial (2 s dobrando até 60 s) nas falhas de rede,
  cache SQLite para retomar de onde parou e um marco versionado que pula o que já foi processado.
- **Proteção de dados pessoais:** o nome do autuado e o caminho local ficam só no banco privado.
  No JSONL público o campo sai e o nome vira `[AUTUADO]` no texto, no assunto e no nome do
  arquivo. `scripts/verificar_acervo_publico.py` confere o que vai ser publicado e falha se
  encontrar um autuado, sem diferenciar caixa, acentos e pontuação.
- **Legislação com redação revogada:** as normas consolidadas trazem a redação antiga riscada.
  O texto passa pelo HTML do LibreOffice, que mantém o risco; os trechos riscados viram posições
  no texto e cada lei é dividida em artigos (ou itens, nas tabelas de penalidades), com capítulo e
  seção.
- **Leitura dos autos como pacote:** [`autos_pbh`](autos_pbh/README.md) lê o PDF do auto (SIF
  legado, em tabelas, e SIF novo, em duas colunas) e o relatório de vistoria. É tipado (mypy
  strict), testado com PDFs sintéticos e instalável à parte, pelo Git com etiqueta, para que a API
  do site use a mesma leitura.
- **Fonte de autos plugável:** o pipeline depende só de um contrato pequeno (`entrar()` e
  `pdf_do_auto()`). O conector de produção usa login de servidor e fica fora do Git; os testes e
  quem não tem acesso usam uma pasta de PDFs (veja [conectores/](conectores/README.md)).
- **Atualização diária na AWS:** contêiner no ECS Fargate agendado pelo EventBridge Scheduler, com
  estado no S3, segredos no SSM, permissões mínimas e alerta por e-mail (veja abaixo).
- **Testes sem rede:** Drive, fonte de autos e leitura de PDF são substituídos por versões falsas;
  a CI roda ruff e pytest em cada pull request.

## Como rodar

Requisitos: Python 3.12+, LibreOffice (para `.doc` e planilhas) e, opcionalmente, `tesseract` e
`pdftoppm` para OCR.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

Configuração, toda fora do Git:

| O quê | Onde |
| --- | --- |
| OAuth do Google Cloud (leitura do Drive) | `credentials.json` (o `token.json` é criado no primeiro uso) |
| Login da fonte de autos | `.env` com `SIF_USER` e `SIF_PASS` |
| Outra fonte de autos | `FONTE_AUTOS=pasta:/caminho/dos/pdfs` |
| Pasta do site que recebe o JSONL | `SITE_DIR` (padrão: `../jurisprudencia-juntas`) |

Atualização completa (organização, votos novos, links públicos, pareceres e legislação), com o
Python do `.venv` se ele existir:

```bash
./atualizar.sh
```

Cada etapa também roda sozinha; opções, saídas e detalhes de cada script estão em
[docs/pipeline.md](docs/pipeline.md).

## Atualização diária na AWS

```mermaid
flowchart LR
    A[EventBridge Scheduler<br>3h, todo dia] --> T[ECS Fargate<br>contêiner do extrator]
    S[(S3<br>bancos e arquivos brutos)] <--> T
    P[(SSM Parameter Store<br>segredos)] --> T
    T -->|git push do acervo| G[jurisprudencia-juntas]
    G -->|deploy sem tirar o site do ar| W[site]
    T -. falhou .-> E[SNS: e-mail]
```

- **Contêiner** ([Dockerfile](Dockerfile)): Python 3.12, LibreOffice, tesseract/poppler e um Chromium
  sem janela para a fonte de autos. Nenhuma credencial nem dado entra na imagem.
- **Rodada** ([aws/tarefa_diaria.sh](aws/tarefa_diaria.sh)): traz o estado do S3, roda o extrator
  e, se o acervo mudou, retreina a IA do site e publica com `git push`; o deploy do site troca a
  versão sem tirá-lo do ar. Dia sem novidade não gera commit nem deploy. O estado só volta ao S3
  depois de publicar: se algo falhar, a próxima rodada refaz. Se o extrator falhar (SIF ou Drive
  instável), a tarefa espera 30 minutos e tenta de novo, até 3 vezes; senha recusada não se repete.
- **Infraestrutura como código** ([aws/tarefa_diaria.yaml](aws/tarefa_diaria.yaml), CloudFormation):
  ECR, bucket versionado e criptografado (só HTTPS), cluster, agenda e alerta. A tarefa só lê os
  próprios parâmetros e só escreve no próprio bucket; a agenda só pode iniciar essa tarefa; o push
  usa uma chave de deploy restrita ao repositório do site. Subrede pública só com saída, sem NAT:
  custa cerca de US$ 1 por mês.
- **Operação** ([aws/publicar.sh](aws/publicar.sh)): `infra`, `imagem`, `segredos` (gravados por
  arquivo, nunca na linha de comando), `estado` e `rodar` (roda agora e acompanha). `rodar verificar`
  só confere, a partir da AWS, o token do Drive, o login no SIF e o PDF de um auto conhecido;
  `SEM_PUBLICAR=1` faz a rodada inteira sem push e sem gravar o estado.

## O índice publicado

Cada linha de `site_data/votos.jsonl` é uma decisão:

| Campo | Conteúdo |
| --- | --- |
| `file_id`, `nome_arquivo` | arquivo de origem no Drive |
| `instancia`, `decisao_instancia` | 1ª ou 2ª instância |
| `protocolo`, `assunto` | dados do processo |
| `texto` | texto integral da decisão, com o autuado mascarado |
| `autos` | autos citados: número, tipo, lei, infração, dispositivo transgredido, local |
| `drive_view_url`, `drive_preview_url`, `drive_file_id_publico` | cópia pública no Drive |

## Testes

```bash
pip install -r requirements-dev.txt
ruff check . && ruff format --check .
pytest --cov
```

O pacote `autos_pbh` tem a CI própria (ruff, mypy strict e pytest com cobertura mínima de 90%):

```bash
cd autos_pbh && pip install -e . --group dev && mypy && pytest --cov
```

## Estrutura

```text
baixar_e_organizar_por_ato.py     pipeline em 3 estágios: Drive -> texto -> autos -> LEI/ATO
preparar_acervo_publico.py        índice das decisões e votos.jsonl público (incremental)
preparar_pareceres.py             pareceres e legislação (OCR, riscado, artigos)
legislacao.py                     HTML -> texto com riscado; divisão em artigos
atualizar_links_drive_publico.py  links da cópia pública de cada decisão
atualizar_autos_drive.py          PDF dos autos no Drive e a lista que o site usa
fonte_autos.py                    contrato da fonte de autos e leitura de pasta
caminhos.py                       pasta do site (SITE_DIR)
autos_pbh/                        pacote: leitura do PDF do auto e do relatório de vistoria
conectores/                       conectores da fonte de autos (o de produção fica fora do Git)
scripts/verificar_acervo_publico.py  conferência do que vai a público
scripts/autos/                    PDFs dos autos para o site (baixar, enviar ao Drive, mapear)
atualizar.sh                      atualização completa
Dockerfile, aws/                  tarefa diária na AWS (contêiner, rodada, CloudFormation, publicação)
tests/                            testes sem rede
docs/pipeline.md                  documentação detalhada
```

## Licença

[MIT](LICENSE)
