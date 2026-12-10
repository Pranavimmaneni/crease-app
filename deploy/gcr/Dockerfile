# Crease API on Google Cloud Run (9 Dec 2026, Pranav: $0 host). Built from the folder that make_context.ps1 makes
# (outside git): api/ (code) + data/crease/ (warehouse v3, text index, squads, auction pool). The data is in the
# image, so a cold start does not download it. No secret is in this image: the 5 secrets are set on the service.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1
WORKDIR /app/api
COPY api/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY api/ /app/api/
COPY data/crease/ /srv/crease/
# Production values (the same as render.yaml, with Pranav's 9 Dec choices: no invite code, 5 Ask questions a day).
ENV ORIGIN_ONLY=on \
    CLIENT_IP_HEADER=x-real-ip \
    INVITE_REQUIRED=off \
    DAILY_NEW_QUESTIONS=5 \
    QUOTA_TIMEZONE=America/New_York \
    CREASE_FILES_DIR=/srv/crease \
    WAREHOUSE_BACKEND=duckdb \
    WAREHOUSE_DUCKDB=/srv/crease/warehouse/crease.duckdb \
    RAG_INDEX_DIR=/srv/crease/rag_lean_f2 \
    SQUADS_MAPPED_CSV=/srv/crease/squads/squads_upcoming_mapped.csv \
    RUNCACHE_DIR=/tmp/runcache \
    FANTASY_CACHE_DIR=/tmp/fantasy_cache \
    MODEL_PROVIDER=ANTHROPIC \
    LLM_REPLAY=off
# One process (limits and run reservations are in memory); Cloud Run gives $PORT.
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips '*'
