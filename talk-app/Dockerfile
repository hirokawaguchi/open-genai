FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN mkdir -p /data/files

EXPOSE 8026

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8026"]
