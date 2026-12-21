# Füllstand-Agent – Container (läuft auch auf ARM64 / Raspberry Pi)
FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-tflite.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && (pip install --no-cache-dir -r requirements-tflite.txt || echo "TFLite-Laufzeit nicht verfügbar – Regel-Logik aktiv")
COPY fuellstand ./fuellstand
COPY scripts ./scripts
COPY demo_images ./demo_images
COPY run.py config.example.yaml ./
ENV FA_CONFIG=/app/data/config.yaml
VOLUME ["/app/data"]
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/health')" || exit 1
CMD ["python", "run.py"]
