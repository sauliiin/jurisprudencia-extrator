# Imagem da tarefa diária (aws/tarefa_diaria.sh): Python, LibreOffice (.doc e planilhas), OCR
# (tesseract e poppler) e um Chromium sem janela para a fonte de autos. Credenciais e dados não
# entram na imagem: vêm do SSM e do S3 quando a tarefa roda.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/navegadores \
    TZ=America/Sao_Paulo

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       awscli ca-certificates curl git libatomic1 openssh-client \
       libreoffice-writer-nogui libreoffice-calc-nogui \
       tesseract-ocr tesseract-ocr-por poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Chaves SSH publicadas pelo GitHub (o push do acervo confere o servidor).
RUN curl -fsS https://api.github.com/meta \
    | python3 -c 'import json,sys; print("\n".join("github.com " + k for k in json.load(sys.stdin)["ssh_keys"]))' \
    > /etc/ssh/ssh_known_hosts

WORKDIR /app
COPY requirements.txt .
COPY autos_pbh ./autos_pbh
# numpy e scipy: o retreino da IA do site, que roda no clone do jurisprudencia-juntas.
RUN pip install -r requirements.txt playwright==1.66.0 numpy scipy \
    && python -m playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

COPY . .
RUN useradd --create-home --uid 10001 extrator && chown -R extrator /app
USER extrator

ENTRYPOINT ["bash", "aws/tarefa_diaria.sh"]
