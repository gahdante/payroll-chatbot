# Imagem da API. O frontend é estático e pode ser servido por qualquer servidor web.
#
#   docker build -t payroll-chatbot .
#   docker run --rm -p 8000:8000 --env-file .env -e HOST=0.0.0.0 payroll-chatbot
FROM docker.io/library/python:3.15-slim

WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# Antes do código: enquanto as dependências não mudam, esta camada vem do cache.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app app
COPY data data

RUN useradd --system --no-create-home chatbot
USER chatbot

ENV HOST=0.0.0.0 PORT=8000 LOG_FORMAT=json
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s \
    CMD ["python", "-c", "import os, urllib.request as u; u.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health')"]
CMD ["python", "-m", "app"]
