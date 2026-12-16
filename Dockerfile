FROM python:3.12-slim AS proto-builder
WORKDIR /build
RUN pip install --no-cache-dir "grpcio-tools>=1.66"
COPY proto ./proto
COPY scripts/gen_proto.py ./scripts/gen_proto.py
RUN python scripts/gen_proto.py

FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=proto-builder /build/alocacao/v1 ./alocacao/v1
RUN touch ./alocacao/__init__.py

FROM base AS app
COPY alocacao ./alocacao
COPY schema.sql ./schema.sql
COPY --from=proto-builder /build/alocacao/v1 ./alocacao/v1
RUN touch ./alocacao/__init__.py
USER nobody
EXPOSE 50051
CMD ["python", "-m", "alocacao"]

FROM base AS gateway
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY gateway ./gateway
COPY index.html ./index.html
RUN mkdir -p /data \
    && chown nobody:nogroup /data
USER nobody
EXPOSE 8080
CMD ["python", "-m", "gateway"]
