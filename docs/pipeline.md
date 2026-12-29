# Pipeline do acervo

Documentação detalhada do extrator (Drive → texto → autos do SIF → índice → JSONL público). A
visão geral está no [README](../README.md); o site, a API e o agente que consomem o JSONL estão em
[jurisprudencia-juntas](https://github.com/sauliiin/jurisprudencia-juntas).

O pipeline baixa os votos dos relatores do Google Drive, lê as decisões em PDF, Word e Google Docs,
consulta os autos de infração citados e organiza os arquivos por `LEI / ATO OU FATO CONSTITUTIVO`.
O fluxo principal está em `baixar_e_organizar_por_ato.py`; `preparar_acervo_publico.py` monta o
índice e o JSONL público, com o nome do autuado mascarado.

## O Que O Código Faz

O script trabalha em 3 estágios paralelos, ligados por filas:

```text
indexação do Drive -> download dos arquivos -> organização por lei/ato
```

1. A indexação procura, no Google Drive, as pastas de interesse:
   - 1ª instância: pastas `SESSÃO NNN` (inclusive as sessões novas após a 449).
   - 2ª instância: pastas com variações de `Votos dos Relatores`.

2. O download baixa os arquivos encontrados:
   - PDF é baixado como `.pdf`.
   - Google Docs é exportado como `.txt`.
   - Word é mantido como `.docx` ou `.doc`.
   - Arquivos temporários usam `.part` até o download terminar.

3. A organização lê o texto do voto e decide o que fazer:
   - Se o texto não tiver `DISPOSITIVO DA DECISÃO`, o arquivo é tratado como
     não-decisão e não consulta o SIF.
   - Se for ATA, controle de votação ou documento genérico de sessão, também é
     descartado antes do SIF, mesmo que contenha vários `Dispositivo da decisão`
     no corpo.
   - Se for decisão, extrai protocolo, assunto e autos encontrados no voto.
   - Para cada auto, consulta o SIF (legado e, se faltar lá, o SIF novo; veja
     "Fonte dos autos" abaixo), lê o PDF do auto e extrai:
     - lei;
     - ato ou fato constitutivo da infração.
   - Se nenhum auto da decisão tiver PDF no SIF (legado nem novo), a decisão
     fica de fora (conta como "sem ato").
   - Copia o voto para a saída final:

```text
pdfs_por_lei_e_ato/<instancia>/<LEI>/<ATO>/arquivo
```

Depois que um arquivo bruto é processado, ele é apagado da pasta temporária de
download. Ou seja, `votos_relatores_pdfs/` funciona como área de trabalho do
pipeline, não como acervo final permanente, exceto quando se usa `--so-download`.

## Fluxo Completo

```text
Google Drive
  |
  | indexa pastas e arquivos permitidos
  v
pipeline_cache.db
  |
  | baixa PDF, Google Docs e Word
  v
votos_relatores_pdfs/
  |
  | extrai texto, filtra não-decisões, acha autos
  v
SIF
  |
  | extrai lei e ato do PDF do auto
  v
pdfs_por_lei_e_ato/
  |
  | registra protocolo, assunto e atos
  v
assuntos.csv
```

## Preparação

Instale as dependências Python:

```bash
python3 -m pip install -r requirements.txt
```

Para processar arquivos `.doc`, também precisa haver LibreOffice disponível no
sistema. O script tenta encontrar `soffice`, `libreoffice` ou a instalação via
Flatpak.

Coloque o OAuth do Google Cloud em:

```text
credentials.json
```

Na primeira execução o navegador abre para autorizar acesso somente leitura ao
Google Drive. O token local fica salvo em:

```text
token.json
```

O login da fonte de autos fica no ambiente, nunca no código. O conector de
produção lê `SIF_USER` e `SIF_PASS` de um `.env` na raiz (ignorado pelo Git):

```bash
SIF_USER=seu_usuario
SIF_PASS=sua_senha
```

O `atualizar.sh` carrega esse arquivo automaticamente. Para rodar os scripts
Python diretamente, exporte as variáveis antes (`set -a; . ./.env; set +a`).

O que o extrator publica (`site_data/*.jsonl` e `marco_atualizacao.json`) vai
para a pasta do site, indicada por `SITE_DIR` (padrão: `../jurisprudencia-juntas`).

### Fonte dos autos

O PDF de cada auto vem de uma fonte plugável (`fonte_autos.py`), escolhida por
`FONTE_AUTOS`:

- `FONTE_AUTOS=pasta:/caminho` lê `<AUTO>.pdf` de uma pasta (testes ou autos já
  baixados);
- `FONTE_AUTOS=conectores.<modulo>` importa um conector que tenha `criar_fonte()`;
- sem a variável, usa `conectores.sif_legado`, o conector do SIF da prefeitura.
  Ele fica fora do Git, porque usa o login de servidor e endereços internos (veja
  [conectores/README.md](../conectores/README.md)).

O SIF antigo saiu de produção; o conector consulta o SIF novo, que só tem os autos
do SIF legado. Auto fora do legado volta como "sem resultado", não como erro. O
legado não tem todos os autos do SIF antigo: numa amostra de dezembro de 2026, 31
de 40 autos que tinham PDF no SIF antigo voltaram (de todos os anos, 2014 a 2026).
Os PDFs que voltam têm o mesmo layout e geram as mesmas pastas `LEI/ATO` (37 de 37
na comparação com o SIF antigo).

Os autos criados depois da migração não estão no legado. Para esses, o conector
busca o auto no SIF novo pelo número, sem filtro de status (ativos e cancelados,
como "Todos" na tela), e baixa o relatório em PDF pelo id interno. O PDF do SIF
novo tem outro layout: duas colunas e nenhuma tabela (`NOME/RAZÃO SOCIAL`,
`DESCRIÇÃO DA INFRAÇÃO`, `LOCAL DA CONSTATAÇÃO`, `DISPOSITIVO LEGAL TRANSGREDIDO`).
O leitor recorta o valor de cada rótulo pela posição na página e grava os campos
em maiúsculas, como os do legado. Num teste de carga (dezembro de 2026), o SIF
novo aguentou 8 consultas em paralelo sem erro e sem ficar mais lento; com 12 já
demorava 35% mais. O conector usa 8.

Regra: se nenhum auto citado na decisão voltar da fonte, a decisão é
desconsiderada (no índice público, vai para os pulados com o motivo `autos sem
PDF no SIF (nem no legado nem no novo)`; no organizador, conta como "sem ato").
As decisões puladas antes da busca no SIF novo (motivo `autos fora do SIF
legado`) são reprocessadas na rodada seguinte. Se ao menos um voltar,
segue o fluxo normal. Decisão que não cita auto nenhum continua no acervo. Auto
que o índice já conhece (de uma decisão já indexada) não é consultado de novo.

Os scripts entram na fonte uma vez, antes de começar; com o acesso recusado,
param na hora com a mensagem, em vez de falhar item a item.

## Como Rodar

Execução padrão:

```bash
python3 -u baixar_e_organizar_por_ato.py
```

Execução longa com log e PID:

```bash
nohup python3 -u baixar_e_organizar_por_ato.py \
  --index-workers 60 \
  --download-workers 30 \
  --organize-workers 24 \
  --sif-rate 10.0 \
  > pipeline_ato.log 2>&1 &
echo $! > pipeline_ato.pid
```

Acompanhar:

```bash
tail -f pipeline_ato.log
```

Retomar uma execução aproveitando cache e pulando o que já foi organizado:

```bash
python3 -u baixar_e_organizar_por_ato.py --continuar
```

Refazer o índice do Drive:

```bash
python3 -u baixar_e_organizar_por_ato.py --refresh-index
```

Reconsultar o SIF para todos os votos:

```bash
python3 -u baixar_e_organizar_por_ato.py --refresh-sif
```

## Legislação

As leis, os decretos e as tabelas de penalidades ficam na pasta pública do Drive
`1WUOuLv7-ddLERjUpNc7klpH9KjxNnzlm` e são indexados pelo mesmo
`preparar_pareceres.py`, no modo `--legislacao`:

```bash
python3 -u preparar_pareceres.py --legislacao
```

Esse modo grava `site_data/legislacao.jsonl` com o texto inteiro de cada arquivo e:

- **categoria = norma**, tirada do nome do arquivo (`lei10534_Anexo II...xls` entra
  em `Lei 10.534`);
- **redação revogada**: os textos "-atual" trazem a redação antiga riscada, seguida
  da vigente. A extração passa pelo HTML do LibreOffice, que preserva o risco, e os
  trechos riscados ficam em `riscado` (posições no texto). O site os mostra riscados;
- **dispositivos**: o texto dividido em artigos (ou em itens, nas tabelas de
  penalidades), com capítulo/seção e a marca de revogado. No site, cada dispositivo é
  um resultado, e a prévia mostra o artigo destacado dentro da norma inteira.

A leitura do HTML, a divisão em artigos e a leitura das citações dos autos ficam em
`legislacao.py`. Arquivos editados no Drive são reindexados pela data de
modificação, e os apagados saem do índice, nos pareceres e na legislação.

## Acervo Público

Pasta canônica para o site de busca. Diferente de `pdfs_por_lei_e_ato/`, ela
guarda uma única cópia de cada voto, então um voto com vários autos/atos não é
duplicado.

### Atualização incremental (recomendada)

Para descobrir e processar somente arquivos novos ou alterados desde a última
atualização:

```bash
python3 -u preparar_acervo_publico.py --buscar-novos
```

Esse modo consulta no Drive apenas os metadados com `modifiedTime` posterior ao
último scan, mantém o cache existente e cria uma fila persistente de pendências.
Só essa fila é baixada; os demais arquivos não são baixados nem reprocessados.
Uma sobreposição de cinco minutos na consulta, combinada com deduplicação por
`file_id` e `modifiedTime`, evita perder arquivos na virada entre duas
execuções sem baixar novamente uma revisão já concluída.

Se o SQLite local não existir ou estiver incompleto, o script restaura nele os
registros do `site_data/votos.jsonl` antes de exportar. Assim, uma atualização
pequena é mesclada ao índice existente em vez de substituí-lo apenas pelos
arquivos novos.

Para definir manualmente o início da primeira consulta incremental:

```bash
python3 -u preparar_acervo_publico.py \
  --buscar-novos \
  --desde 2026-06-01T00:00:00-03:00
```

Depois, envie à pasta pública o que ainda não está lá e reaplique os links no
índice:

```bash
python3 -u atualizar_links_drive_publico.py ID_DA_PASTA_PUBLICA
```

O pipeline lê o Drive com um token somente leitura (`token.json`). O envio usa um
segundo token (`token_envio.json`, escopo `drive.file`), criado uma vez com
`--autorizar-envio`; sem ele, ou com ele vencido, o script só avisa. Os registros
que ainda não foram enviados permanecem pesquisáveis e exibem a prévia textual
no site.

Crie/atualize a pasta bruta e o índice enriquecido com:

```bash
python3 -u preparar_acervo_publico.py
```

Para testar em poucos arquivos antes da execução completa:

```bash
python3 -u preparar_acervo_publico.py --limit 10
```

Para recriar o índice do zero, sem manter registros de testes anteriores:

```bash
python3 -u preparar_acervo_publico.py --rebuild
```

Ou para processar um arquivo específico do cache do Drive:

```bash
python3 -u preparar_acervo_publico.py --file-id ID_DO_ARQUIVO
```

O script gera:

```text
votos_brutos/<instancia>/voto-unico
indice_busca.db
site_data/votos.jsonl
marco_atualizacao.json
```

O índice salva o voto uma vez e relaciona apenas os autos encontrados no campo
`Assunto` da decisão, por exemplo `cancelamento ou prazo para cumprimento do(s)
auto(s) n° 20230011362AN, 20230011294AI`. Para cada auto, consulta o SIF legado
(ou reaproveita o auto já guardado no índice) e extrai os campos que o site deve
exibir:

- autuado: `NOME (RAZÃO SOCIAL OU PESSOA FÍSICA)`;
- infração: `ATO OU FATO CONSTITUTIVO DA INFRAÇÃO`;
- dispositivo legal transgredido: `DISPOSITIVO LEGAL TRANSGREDIDO`;
- local da constatação: `LOCAL DA CONSTATAÇÃO DA INFRAÇÃO`;
- tipo de decisão: `Decisão de 1ª instância` ou `Decisão de 2ª instância`.

O autuado e o caminho local do arquivo (`caminho_bruto`) ficam só no
`indice_busca.db`. No `site_data/votos.jsonl` publicado, o campo `autuado` sai
dos autos, o nome é trocado por `[AUTUADO]` no texto, no assunto e no nome do
arquivo, e `caminho_bruto` não é gravado.

Por padrão, ATAs, pautas e documentos sem `DISPOSITIVO DA DECISÃO` são removidos
de `votos_brutos/` e registrados como pulados no índice. Para mantê-los na pasta
bruta mesmo assim:

```bash
python3 -u preparar_acervo_publico.py --manter-nao-decisoes
```

### Marco De Retomada

`marco_atualizacao.json` é versionado no Git e funciona como um ponto de
retomada leve do acervo público. A cada execução de
`preparar_acervo_publico.py`, o script lê esse arquivo no início e pula os
`file_id` já anotados como votos indexados ou documentos pulados. No fim da
execução, o marco é regravado com contagens atuais do banco, JSONL, pasta bruta
e IDs processados.

Isso evita baixar e varrer tudo de novo em execuções normais, mesmo que
`indice_busca.db` e `votos_brutos/` continuem fora do Git. Para forçar uma
varredura sem usar o marco:

```bash
python3 -u preparar_acervo_publico.py --ignorar-marco
```

Para recriar tudo do zero, inclusive o SQLite local:

```bash
python3 -u preparar_acervo_publico.py --rebuild
```

O script `atualizar_links_drive_publico.py` também atualiza o mesmo marco com a
pasta pública do Drive e o total de registros que receberam link público.

Para dar a cada decisão o link do PDF na pasta pública do Google Drive:

```bash
python3 -u atualizar_links_drive_publico.py 1LW-tLhZfsc8l1-vBFqrFK86rtuUPIDer
```

Com `token_envio.json`, o script primeiro sobe a cópia bruta de cada decisão do
JSONL que ainda não tem link, na subpasta da instância (`1a_instancia/`,
`2a_instancia/`) e com o mesmo nome de `votos_brutos/`. A cópia que faltar no
computador é baixada de novo do Drive de origem.

O token usa o escopo `drive.file`, o único de escrita que o Google libera para um
app sem verificação (o acesso total ao Drive é bloqueado). Com ele o app só
enxerga o que ele mesmo criou, então as decisões novas vão para uma pasta do app,
`votos_brutos_site/`, criada na raiz do Drive com leitura para quem tiver o link.
O ID dela fica no marco (`public_drive.envio_folder_id`), e os links casam com as
duas pastas: a pública antiga, montada à mão, e a do app. Para criar o token (uma
vez, abre o navegador):

```bash
python3 atualizar_links_drive_publico.py 1LW-tLhZfsc8l1-vBFqrFK86rtuUPIDer --autorizar-envio
```

Depois, casa os arquivos pelo nome gerado em `votos_brutos/` e grava no JSONL:

- `drive_file_id_publico`;
- `drive_view_url`;
- `drive_preview_url`.

`--sem-envio` só casa os links. O script sai com código 1 enquanto sobrar
decisão sem link; o `atualizar.sh` trata isso como aviso.

## Atualização Completa (`atualizar.sh`)

Para não rodar cada script manualmente, `atualizar.sh` executa em sequência a
organização por lei/ato, a atualização incremental de votos, os links públicos,
o PDF dos autos no Drive, os pareceres e a legislação, gravando o JSONL na pasta do site (`SITE_DIR`):

```bash
SITE_DIR=../jurisprudencia-juntas ./atualizar.sh
```

Ele exige `credentials.json`, `token.json` e o `.env` com o login da fonte de
autos na raiz (veja [Preparação](#preparação)). `ORGANIZAR=0` pula o passo 1 (a
cópia local por lei/ato), como faz a tarefa diária na AWS (`aws/`), que também roda
com `SEM_INTERACAO=1`: se o token do Google precisar de nova autorização, ela falha
com a mensagem em vez de esperar pelo navegador. A publicação (IA do site, índice
da API, commit e push) fica no `atualizar_tudo.sh` do site, que chama este
script primeiro.

## Saídas

### `pdfs_por_lei_e_ato/`

Saída final dos votos organizados:

```text
pdfs_por_lei_e_ato/
  1a_instancia/
    LEI 9725_09/
      OCUPAR, HABITAR OU UTILIZAR EDIFICAÇÃO/
        voto.pdf
  2a_instancia/
    LEI 11181_19/
      INSTALAR TOLDO SEM LICENÇA PRÉVIA/
        voto.docx
```

O nome da pasta do ato é normalizado pelo código:

- usa caixa alta;
- remove números soltos e `AFERIDA`, que aparecem como lixo do SIF;
- usa no máximo 7 primeiras palavras;
- remove conectivos soltos no fim, como `DA`, `DE`, `DO`, `E`, `OU`, `COM`,
  `SEM`, `POR`;
- limita o nome a 120 caracteres.

### `assuntos.csv`

CSV gerado durante a organização:

```csv
protocolo,assunto,ato_constitutivo
```

Por padrão ele é retomado em modo append e evita linhas duplicadas. Para recriar
do zero:

```bash
python3 -u baixar_e_organizar_por_ato.py --fresh-csv
```

Para não gerar CSV:

```bash
python3 -u baixar_e_organizar_por_ato.py --no-csv
```

### `pipeline_cache.db`

Cache SQLite usado para acelerar retomadas:

- `arquivos`: arquivos descobertos no Drive;
- `index_folders`: pastas-raiz já indexadas;
- `meta`: marcadores globais, como índice completo;
- `sif_pares`: pares `(lei, ato)` por voto.

Um voto salvo no cache com lista vazia significa: já foi processado e não teve
par lei/ato útil.

## Filtro De Documentos De Sessão

ATAs, controles de votação e documentos genéricos de sessão são descartados
dentro do fluxo principal, logo depois da extração de texto e antes de qualquer
consulta ao SIF. Isso evita que documentos com vários trechos `Dispositivo da
decisão` sejam tratados como votos individuais.

O filtro também normaliza nomes com prefixos soltos, como `_ATA...`, `- ATA...`
ou `Cópia de ATA...`, e só descarta quando o conteúdo confirma que é documento
de sessão.

## Principais Opções

| Opção | Padrão | Descrição |
| --- | --- | --- |
| `--tipos` | `pdf,gdoc,docx,doc` | Formatos aceitos na indexação. |
| `--instancia` | `ambas` | Processa `1`, `2` ou `ambas`. |
| `--output` | `votos_relatores_pdfs` | Área de download bruto/temporário. |
| `--ato-output` | `pdfs_por_lei_e_ato` | Saída final por lei e ato. |
| `--credentials` | `credentials.json` | OAuth do Google Cloud. |
| `--token` | `token.json` | Token OAuth local. |
| `--cache` | `pipeline_cache.db` | Banco SQLite de cache. |
| `--index-workers` | `60` | Paralelismo da indexação. |
| `--download-workers` | `30` | Paralelismo dos downloads. |
| `--organize-workers` | `24` | Paralelismo da organização. |
| `--doc-concurrency` | `3` | Conversões `.doc` simultâneas via LibreOffice. |
| `--sif-rate` | `10.0` | Limite global de consultas SIF por segundo. |
| `--csv-output` | `assuntos.csv` | Caminho do CSV. |
| `--fresh-csv` | desligado | Recria o CSV do zero. |
| `--no-csv` | desligado | Não escreve CSV. |
| `--so-download` | desligado | Baixa arquivos sem organizar nem consultar SIF. |
| `--refresh-index` | desligado | Ignora o índice salvo e reindexa o Drive. |
| `--refresh-sif` | desligado | Limpa pares do SIF e consulta tudo de novo. |
| `--no-cache` | desligado | Desativa o cache SQLite. |
| `--continuar` | desligado | Pula votos já organizados ou já marcados sem par. |
| `--max-retries` | `20` | Tentativas por falha de rede. `0` significa infinito. |

## Leitura Por Formato

| Formato | Como é lido |
| --- | --- |
| `.pdf` | `pdfplumber`, usando as primeiras páginas do voto. |
| Google Docs | Exportado pela API do Drive como texto `.txt`. |
| `.docx` | `docx2txt`. |
| `.doc` | Conversão para texto via LibreOffice. |

O PDF de cada auto citado é lido pelo pacote [`autos_pbh`](../autos_pbh/README.md):
tabelas no SIF legado, recorte por coluna no SIF novo. Além dos campos que o acervo
usa, o pacote devolve o número impresso, a data da constatação e o prazo de defesa,
que o site do relator usa.

Se uma dependência opcional estiver ausente, o script avisa no início. Arquivos
que não puderem ser lidos entram na contagem `Sem ato`.

## Progresso No Log

O log mostra um painel a cada 3 segundos com:

- início, tempo transcorrido e previsão de fim;
- pastas indexadas;
- arquivos descobertos, baixados, já existentes e pulados;
- progresso geral;
- autos verificados no SIF;
- tamanho das filas;
- organizados, sem ato e erros;
- atos mais frequentes até o momento.

Exemplo:

```text
---------- [10:45:38] ----------
Pastas indexadas :  638 / 638
Arquivos descob. : 16392
Baixados         :  16392  (36 novos + 16356 já tinham)

Progresso geral  :   7376 / 16392  (45.0%)
Autos verificados:  29451 / 29519  (99.8%)

Fila download    :    0  |  Fila organizar: 9016
Organizados      :   6744  |  Sem ato: 632  |  Erros: 0
```

## Arquivos Ignorados Pelo Git

Os artefatos locais ou sensíveis ficam fora do Git:

- `credentials.json`
- `token.json`
- `.env` (login da fonte de autos)
- `conectores/*`, exceto `__init__.py` e `README.md` (o conector de produção)
- `votos_relatores_pdfs/`
- `pdfs_por_lei_e_ato/`
- `votos_brutos/`
- `pareceres_brutos/` e `legislacao_brutos/`
- `assuntos.csv`
- `indice_busca.db`
- `pipeline*_cache.db`
- `site_data/arquivos_sem_link_publico.txt`
- `*.log`
- `*.pid`
- `*.part`
- `__pycache__/`

O `site_data/votos.jsonl` e o `marco_atualizacao.json` (ponto de retomada do
acervo público) ficam versionados no repositório do site, não aqui.

## PDFs Dos Autos

No site, o número de cada auto abre o PDF do Drive listado em
`site_publico/Autos/manifest.json` (`{auto: file_id}`). Auto fora da lista cai na
página do SIF legado, que não existe para os autos do SIF novo.

`atualizar_autos_drive.py` (passo 3b do `atualizar.sh`, todo dia na AWS) mantém a
lista: pega os autos com PDF citados em `site_data/votos.jsonl`, baixa da fonte
de autos (o legado e, se der 404 lá, o SIF novo) o PDF dos que faltam, sobe cada
um para a subpasta `autos` da pasta pública do app (`token_envio.json`, escopo
`drive.file`) e grava a lista. É retomável, e o que falhar volta na rodada
seguinte. Antes de subir, confere se o número impresso no PDF é o do auto pedido:
o legado às vezes devolve o PDF de outro auto (pedido o `20220007520AF`, veio o
`20220006273AN`), e esse PDF não sobe.

### Scripts sob demanda (`scripts/autos/`)

Scripts fora do `atualizar.sh`, usados na carga inicial, que mantêm os PDFs dos autos de
infração acessíveis pelo site (gravam em `site_publico/Autos/` da pasta do site):

1. `scripts/autos/baixar_autos.py` baixa da fonte de autos os PDFs dos autos
   citados em `site_data/votos.jsonl` para `site_publico/Autos/` (retomável). Os
   autos sem PDF na fonte ficam listados em `_sem_pdf.txt`.
2. `scripts/autos/upload_autos_drive.py` envia essa pasta para o Google Drive
   (escopo de escrita, token separado em `token_upload.json`).
3. `scripts/autos/mapear_autos_drive.py` gera `site_publico/Autos/manifest.json`,
   que o site usa para apontar cada auto para o arquivo no Drive.

## Observações

- A pasta final organizada por lei/ato é `pdfs_por_lei_e_ato/`.
- A fonte canônica do site público é `votos_brutos/` + `site_data/votos.jsonl`.
- `votos_relatores_pdfs/` é área intermediária e pode ficar vazia ao fim.
- A consulta de autos tem rate-limit global. Aumentar `--organize-workers` não
  passa do limite definido em `--sif-rate`.
- Falhas transitórias de rede usam retry com backoff (no SIF, 4 tentativas por
  auto). Se uma decisão estourar o limite, ela vai para a tabela `pendencias` do
  índice (com o erro e quantas vezes já falhou) e o pipeline segue: o resto é
  publicado e a decisão pendente é tentada de novo na rodada seguinte. Na tarefa
  diária, o índice vai para o S3, então a pendência passa de um dia para o outro.
- Na tarefa diária da AWS, se o extrator falhar, ele roda de novo depois de 30 minutos, até 3 vezes
  (`TENTATIVAS_EXTRATOR` e `ESPERA_EXTRATOR`, em segundos). Senha recusada na fonte de autos
  (`ErroAcessoRecusado`, código de saída 3) não se repete, para não bloquear o usuário.
- Para incluir novos formatos em um índice já salvo, use `--refresh-index`.
