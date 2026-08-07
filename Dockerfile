# syntax=docker/dockerfile:1

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/data/labmate.db \
    FAISS_INDEX_PATH=/data/faiss_index.npz \
    SEED_INCIDENTS_PATH=/data/seed_incidents.json

WORKDIR /app

ARG UID=10001
RUN adduser --disabled-password --gecos "" --home /nonexistent \
      --shell /usr/sbin/nologin --no-create-home --uid "${UID}" labmate \
    && mkdir -p /data \
    && chown labmate:labmate /data

COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

COPY --chown=labmate:labmate . .
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/labmate-entrypoint

USER labmate

EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/status', timeout=3)"]

ENTRYPOINT ["labmate-entrypoint"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
