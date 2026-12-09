FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EMBEDDING_ONNX_PATH=/opt/models/all-MiniLM-L6-v2/model.onnx \
    EMBEDDING_TOKENIZER_PATH=/opt/models/all-MiniLM-L6-v2/tokenizer.json

RUN addgroup --system app && adduser --system --ingroup app app

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY scripts/fetch_embedding_model.py ./scripts/fetch_embedding_model.py
RUN python scripts/fetch_embedding_model.py \
      --output-dir /opt/models/all-MiniLM-L6-v2

COPY app ./app
COPY data ./data

RUN mkdir -p /data/index && chown -R app:app /data

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
COPY app/ ./app/
COPY scripts/ ./scripts/
COPY data/ ./data/
