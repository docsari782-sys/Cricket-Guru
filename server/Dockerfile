FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY server/requirements.txt ./requirements.txt
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get purge -y --no-install-recommends python3-setuptools \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --upgrade pip setuptools wheel jaraco.context \
    && pip install -r requirements.txt \
    && python -m pip install --upgrade 'setuptools>=78.1.1' \
    && python -m pip check \
    && python - <<'PY' \
from importlib.metadata import distributions \
for distribution in distributions(): \
    if (distribution.metadata.get("Name") or "").lower() == "setuptools": \
        print(f"SETUPTOOLS_METADATA version={distribution.version} path={distribution._path}") \
PY
    && groupadd --system cricfy \
    && useradd --system --gid cricfy --home-dir /app cricfy \
    && mkdir -p /data /backups \
    && chown -R cricfy:cricfy /app /data /backups

COPY --chown=cricfy:cricfy server/app ./app

USER cricfy

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4).read()" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
