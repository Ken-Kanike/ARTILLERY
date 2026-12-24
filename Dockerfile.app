# The hosted app: API and agents, small enough for a 512 MB server.
#
#   docker build -f Dockerfile.app -t artilery .
#   docker run -p 8001:8001 --env-file .env artilery

FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ARTILERY_ENV=production PORT=8001
COPY requirements-app.txt .
RUN pip install --no-cache-dir -r requirements-app.txt
COPY agents ./agents
COPY api ./api
COPY shared ./shared
COPY scripts/seed_neo4j.py ./scripts/
RUN useradd --no-create-home artilery
USER artilery
EXPOSE 8001
# One process on purpose: with RUN_WORKERS=true it also runs the agents.
CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT} --no-access-log"]
