# Contexte de construction : la racine du dépôt (docker build -f observabilite/services/Dockerfile .)
FROM python:3.14-slim
RUN useradd --create-home --uid 10001 appli
WORKDIR /app
COPY observabilite/services/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/telemetrie.py observabilite/services/*.py ./
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "commandes:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
