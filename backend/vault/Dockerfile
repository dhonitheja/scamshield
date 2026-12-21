FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements-vault.txt .
RUN pip install --no-cache-dir -r requirements-vault.txt fastapi==0.168.0 uvicorn==0.56.0
COPY backend/vault ./backend/vault
USER 10001
CMD ["python","-m","backend.vault.worker"]
