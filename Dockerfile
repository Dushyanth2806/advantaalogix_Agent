FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src \
    DATA_DIR=/data DATABASE_URL=sqlite:////data/agent.db

# OCR engine (Tesseract is a separate program) with English and Simplified Chinese
RUN apt-get update && apt-get install -y --no-install-recommends         tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim     && rm -rf /var/lib/apt/lists/*
ENV TESSERACT_CMD=/usr/bin/tesseract TESSDATA_DIR=/usr/share/tesseract-ocr/5/tessdata

RUN useradd --create-home --uid 10001 agent && mkdir /data && chown agent:agent /data
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY scripts ./scripts
COPY config ./config
COPY assets ./assets

USER agent
VOLUME ["/data"]

# Health: the loop writes /data/health every cycle; the check passes while it is recent (HEALTH_MAX_AGE_SECONDS).
HEALTHCHECK --interval=120s --timeout=10s --start-period=90s --retries=3   CMD python scripts/health_check.py --alive

# Polling loop. SIGTERM finishes the current cycle, then exits (give it time: docker stop -t 60).
STOPSIGNAL SIGTERM
CMD ["python", "scripts/process_mailbox.py", "--loop", "15"]
