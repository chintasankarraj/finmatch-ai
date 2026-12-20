FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    FINMATCH_DB_PATH=/app/outputs/finmatch.db \
    FINMATCH_AUTO_SYNC_HOURS=6

COPY requirements-app.txt ./
RUN pip install --no-cache-dir -r requirements-app.txt

COPY . .

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; p=os.getenv('PORT','8000'); urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health')"

CMD ["sh", "-c", "python run_app.py --host 0.0.0.0 --port ${PORT:-8000}"]
