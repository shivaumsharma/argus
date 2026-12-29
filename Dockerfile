# One image for the scoring API, the stream consumer and the replay script.
FROM python:3.13-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ARGUS_SERVING_DIR=/store/serving

COPY requirements-serving.txt .
RUN pip install --no-cache-dir -r requirements-serving.txt

COPY backend/ backend/
COPY sql/ sql/
COPY data/raw/ data/raw/

# /store is a volume shared by the consumer (writes) and the API (reads).
RUN useradd --create-home argus && mkdir -p /store data/processed && chown argus /store data/processed
USER argus

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["uvicorn", "backend.scoring.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
