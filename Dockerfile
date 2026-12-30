FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY config ./config
COPY source ./source
COPY frontend ./frontend
COPY scripts ./scripts

EXPOSE 8000
CMD ["uvicorn", "source.tenderlens.api:app", "--host", "0.0.0.0", "--port", "8000"]
