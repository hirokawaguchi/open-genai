FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/data \
    SENTENCE_TRANSFORMERS_HOME=/data

COPY requirements.txt ./
# torch CPU ホイールを使う（GPU 不要・イメージ縮小）
# transformers 5.25 は torch>=2.6 が必要。古い 2.5.1 だと起動時に落ちる。
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.16.0 \
    && pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 80

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "80"]
