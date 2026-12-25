FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY .agents ./.agents

RUN uv pip install --system --no-cache .

ENV KNOW_TYI_HOST=0.0.0.0 \
    KNOW_TYI_PORT=8765 \
    KNOW_TYI_DATA_DIR=/data \
    KNOW_TYI_LOCAL_WORKERS=2

VOLUME ["/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/v1/health').read()"

CMD ["know-tyi", "serve", "--host", "0.0.0.0", "--port", "8765"]
