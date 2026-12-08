# Imagem mínima: Python oficial slim e só a biblioteca padrão.
# Não instala pip packages, navegador, nem o bot antigo.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SPIDERBOT_HOST=0.0.0.0 \
    SPIDERBOT_PORT=8080 \
    SPIDERBOT_MODE=paper \
    SPIDERBOT_LIVE_TRADING=false \
    SPIDERBOT_DATA_DIR=/data \
    SPIDERBOT_ENABLE_SCAN=true

WORKDIR /app
COPY spiderbot/__init__.py /app/spiderbot/__init__.py
COPY spiderbot/engine /app/spiderbot/engine

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin spider \
    && mkdir -p /data \
    && chown -R spider:spider /app /data

USER spider
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2).read()"

CMD ["python", "-m", "spiderbot.engine"]
