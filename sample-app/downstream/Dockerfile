FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN groupadd --system appuser && useradd --system --gid appuser appuser

COPY downstream/requirements.txt /app/downstream/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r /app/downstream/requirements.txt

COPY common /app/common
COPY downstream /app/downstream

USER appuser

EXPOSE 8082

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8082/health', timeout=2)" || exit 1

CMD ["uvicorn", "downstream.app:app", "--host", "0.0.0.0", "--port", "8082", "--no-access-log"]
