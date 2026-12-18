FROM python:3.12-slim-bookworm

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    rsync \
    iproute2 \
    smbclient \
    openssh-client \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY static/ ./static/

RUN mkdir -p /app/data /mnt/fnos

ENV PYTHONUNBUFFERED=1 \
    NAS_HUB_HOST=0.0.0.0 \
    NAS_HUB_PORT=8765 \
    NAS_HUB_DATA_DIR=/app/data \
    NAS_HUB_MOUNT_ROOT=/mnt/fnos

EXPOSE 8765

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8765"]
