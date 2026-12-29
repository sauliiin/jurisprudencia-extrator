# Conectores da fonte de autos

O pipeline pega o PDF de cada auto de infração numa **fonte de autos** (`fonte_autos.py`). Um
conector é um módulo nesta pasta com uma função `criar_fonte()` que devolve um objeto com:

```python
def entrar(self) -> None: ...  # login; senha recusada: ErroAcessoRecusado; outra falha: ErroFonteAutos
def pdf_do_auto(self, auto: str) -> bytes | None: ...  # None = a fonte não tem esse auto
```

O conector de produção, `sif_legado.py`, consulta o sistema de fiscalização da prefeitura com o
login de servidor. Ele fica **fora do Git** (esta pasta só versiona este README e o `__init__.py`),
porque depende de credenciais pessoais e de endereços internos. Sem ele, o pipeline funciona com
qualquer outra fonte:

```bash
FONTE_AUTOS=pasta:/caminho/com/os/pdfs python3 -u preparar_acervo_publico.py --buscar-novos
```

Os testes deste repositório usam fontes falsas e não dependem de conector nenhum.
