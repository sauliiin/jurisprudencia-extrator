# autos-pbh

Leitura dos PDFs de autos fiscais e de relatórios de vistoria da Prefeitura de Belo Horizonte.

A fiscalização emite os autos em dois sistemas, com leiautes diferentes:

| Formato | Como o PDF é montado | Rótulos típicos |
|---|---|---|
| SIF legado | Tabelas; o rótulo fica na primeira linha da célula | `ATO OU FATO CONSTITUTIVO DA INFRAÇÃO`, `DATA DE VISTORIA`, `PRAZO PARA RECURSO CONTRA ESTE DOCUMENTO` |
| SIF novo | Duas colunas sem tabelas; o valor fica abaixo do rótulo | `DESCRIÇÃO DA INFRAÇÃO`, `DATA DA CONSTATAÇÃO`, `PRAZO PARA DEFESA CONTRA ESTE DOCUMENTO` |

`ler_auto` reconhece o formato e devolve os mesmos campos para os dois. Os tipos de documento
cobertos são auto de infração (AI), de notificação (AN), de embargo (AE), de interdição (AT) e
relatório de orientação (RO).

## Uso

```python
from autos_pbh import ler_auto, ler_relatorio_vistoria, ocultar_nomes

auto = ler_auto(pdf_do_auto)
if auto.reconhecido:
    print(auto.numero_auto, auto.data_lavratura, auto.prazo_defesa_dias, auto.lei)

relatorio = ler_relatorio_vistoria(pdf_do_relatorio)
consideracoes = ocultar_nomes(relatorio.consideracoes_fiscais, relatorio.nomes_fiscais)
```

| Campo de `DadosAuto` | Origem |
|---|---|
| `numero_auto` | Número impresso no cabeçalho (`20260101011AI`) |
| `autuado`, `infracao`, `local_constatacao` | Rótulos correspondentes, em maiúsculas |
| `dispositivo_legal_transgredido`, `lei` | Dispositivo e a primeira lei citada nele (`LEI 9725/09`) |
| `data_lavratura` | Data da constatação (SIF novo) ou da vistoria (legado e RO) |
| `prazo_defesa_dias` | Prazo de defesa impresso no auto; `None` no RO |
| `prazo_cumprimento_dias` | Prazo para cumprimento das exigências; só no auto de notificação (AN); 0 quando é "Imediato" |

`ler_relatorio_vistoria` devolve as considerações fiscais, os autos lavrados na vistoria e,
apenas para ocultação, os nomes dos fiscais e do contato.

## Privacidade

- A leitura é feita em memória: nada é gravado em disco nem registrado em log.
- As considerações voltam como estão no PDF. Quem usa o resultado oculta os nomes antes de
  exibir o texto. `ocultar_nomes` troca o nome completo por `XXXXXX` sem diferenciar caixa,
  acento e pontuação; menções parciais ("o fiscal Marco") ficam para a revisão humana.
- Os testes usam PDFs sintéticos, gerados no próprio teste com dados fictícios.

## Limites

- `PdfInvalido` para arquivo que não é PDF, auto com mais de 10 páginas e relatório com mais
  de 60.
- PDF digitalizado (imagem, sem texto) não é lido: o resultado é `Formato.DESCONHECIDO`.

## Instalação

```bash
pip install "autos-pbh @ git+https://github.com/sauliiin/jurisprudencia-extrator@autos-pbh-v0.1.0#subdirectory=autos_pbh"
```

## Desenvolvimento

```bash
pip install -e . --group dev
ruff check . && ruff format --check .
mypy
pytest --cov
```
