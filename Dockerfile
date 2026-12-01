FROM python:3.12-slim

WORKDIR /srv/omniops

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv/omniops

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY evals ./evals
COPY scripts ./scripts
COPY tests ./tests

RUN mkdir -p /srv/omniops/data /srv/omniops/logs

EXPOSE 8000

# Inicia el Agente Especialista A2A interno (8001) y el Gateway Principal FastAPI ($PORT / 8000)
CMD ["python", "scripts/start_services.py"]
