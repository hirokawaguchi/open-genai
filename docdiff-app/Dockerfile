FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-writer \
        libreoffice-draw \
        fonts-noto-cjk \
        fontconfig \
    && rm -rf /var/lib/apt/lists/*

COPY docdiff-app/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY shared/docdiff ./docdiff
COPY docdiff-app/app ./app

EXPOSE 8027

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8027"]
