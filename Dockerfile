FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install --no-cache-dir $(grep -vE '^\s*(pytest|ruff)' requirements.txt | tr '\n' ' ')

COPY webapp/ ./webapp/
COPY services/ ./services/
COPY db/ ./db/
COPY config.py ./
COPY demo_photos/ ./demo_photos/
COPY demo_catalog.py ./
COPY data/app.db ./data/app.db

ENV WEBAPP_PORT=8080
EXPOSE 8080
CMD ["python", "-m", "webapp.server"]
