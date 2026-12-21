FROM node:22-slim AS frontend-build
ARG VITE_POSTHOG_KEY
ENV VITE_POSTHOG_KEY=$VITE_POSTHOG_KEY
WORKDIR /app/frontend
COPY app/frontend/package.json app/frontend/package-lock.json ./
RUN npm ci
COPY app/frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY app/backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# Bake the query-embedding model into the image so a cold container never
# downloads it. Only this module is copied first, so the layer stays cached
# across ordinary code changes.
ENV EMBEDDING_MODEL_CACHE_DIR=/app/models
COPY app/backend/services/__init__.py app/backend/services/query_embedding.py ./services/
RUN python -c "from services.query_embedding import get_model; get_model()"
COPY app/backend/ ./
COPY --from=frontend-build /app/frontend/dist ./static

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
