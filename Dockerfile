FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DB_PATH=/data/cloud-sni.db
WORKDIR /srv
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir -r requirements.txt \
 && useradd -r -u 10001 sni && mkdir /data && chown sni /data
COPY app ./app
COPY frontend ./frontend
USER sni
VOLUME /data
EXPOSE 8080 8081
# Single worker: the updater thread lives in this process and SQLite allows one writer.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
