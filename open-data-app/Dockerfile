FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

COPY open-data-app/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY open-data-app/app ./app
COPY open-data-app/samples ./samples
EXPOSE 8026

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8026", "--no-access-log"]
