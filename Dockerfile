FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

# 先裝相依：requirements.txt 沒變就直接用快取
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 以非 root 使用者執行；執行時資料（SQLite、向量索引）放 /app/var，由 volume 保存
RUN useradd --system --uid 10001 --create-home app && mkdir -p /app/var && chown -R 10001 /app/var
USER 10001

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/livez')"
CMD ["uvicorn", "src.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
