FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080 \
    WEB_CONCURRENCY=1 \
    GUNICORN_THREADS=8

WORKDIR /app

RUN groupadd --system floodwatch && useradd --system --gid floodwatch --home-dir /app floodwatch

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=floodwatch:floodwatch app.py floodwatch.py ./
COPY --chown=floodwatch:floodwatch data/ data/
COPY --chown=floodwatch:floodwatch static/ static/
COPY --chown=floodwatch:floodwatch templates/ templates/
COPY --chown=floodwatch:floodwatch scripts/ scripts/
USER floodwatch

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python3 -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','8080')+'/readyz', timeout=3)"

CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-8080} --workers ${WEB_CONCURRENCY:-1} --threads ${GUNICORN_THREADS:-8} --timeout 45 --graceful-timeout 20 --keep-alive 5 --max-requests 1000 --max-requests-jitter 100 --worker-tmp-dir /tmp --access-logfile - --error-logfile - app:app"]
