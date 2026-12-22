# 宿の多言語カード（VPS 用）。データ（SQLite・GTFS・避難場所タイルのキャッシュ）は /app/data に置き、ボリュームで残す
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY scripts ./scripts
RUN useradd --uid 10001 --no-create-home app && mkdir -p /app/data && chown app /app/data
USER app
# Caddy（172.31.250.2）からの転送ヘッダだけを信用する
CMD ["sh", "-c", "[ -f data/gtfs/versions.json ] || python scripts/fetch_data.py kochi; exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips ${CADDY_PROXY_IP}"]
