# Microservico de alocacao — desenho

## Objetivo

Servico sempre ligado que consulta todas as semanas/dias visiveis na pagina semanal do
`envios.adminml.com` a cada 15 minutos, persiste o historico de alocacoes (motorista e
veiculo por servico) no Postgres e expoe consultas via gRPC. O `extract.py` continua
disponivel para extracoes manuais em CSV/JSON.

Fora de escopo: integracao com o Argos, UI, alertas/webhooks, escrita no envios.

## Topologia

- `docker-compose.yml`: `postgres` (16-alpine, volume persistente, rede interna) e `app`
  (imagem Python unica com servidor gRPC `grpc.aio` + loop de coleta no mesmo processo,
  porta 50051 exposta).
- Config por variaveis de ambiente (`.env` fora do git, `.env.example` versionado):
  `DATABASE_URL`, `ENVIOS_USER`, `ENVIOS_PASSWORD`, `ENVIOS_TOTP_SECRET` (ou `*_FILE`
  para Docker secrets), `POLL_INTERVAL_SECONDS=900`, `GRPC_PORT=50051`,
  `GRPC_API_KEY` (opcional; vazio = sem auth), `RETENTION_DAYS=0` (manter tudo).
- Healthcheck do app via `grpc.health.v1`; reflexao gRPC habilitada.

## Coleta

- Login Okta no boot, sessao reaproveitada; re-login em falha/401; TOTP gerado so em
  login novo.
- Ciclo: le a pagina semanal, extrai as abas de semana, consulta 1 chamada por semana
  (blocos de ate 10 dias, limite da API), normaliza 1 registro por servico.
- Primeira coleta imediata no boot; ciclos a cada `POLL_INTERVAL_SECONDS` apos o termino
  do anterior. Extracao sincrona roda em thread (`asyncio.to_thread`).
- Falha de login ou de uma semana nao derruba o servico: registra `poll_runs.status`
  `error`/`partial` com o erro, mantem os dados anteriores e tenta de novo no proximo ciclo.

## Banco

- `poll_runs`: execucao da coleta (inicio, fim, status, semanas jsonb, contagem, erro).
- `service_snapshots`: uma linha por servico por ciclo com dados de motorista/veiculo
  alocados, status, travas e `raw` jsonb. Indices por data/servico, travel_id e polled_at.
- Estado atual = ultimo snapshot por `(service_date, travel_id)`; historico na mesma tabela.
- Retencao opcional via `RETENTION_DAYS` (remove `poll_runs` antigos em cascata).

## gRPC (`alocacao.v1`, proto em `proto/alocacao/v1/alocacao.proto`)

- `GetStatus`, `ListDays`, `ListServices` (filtros por data/intervalo, transportadora,
  facility, alocado motorista/veiculo, travado; paginacao), `GetServiceHistory`.
- Datas `YYYY-MM-DD`. Auth opcional por metadata `x-api-key`.

## Estrutura

- `alocacao/envios_api.py`, `collector.py`, `db.py`, `server.py`, `config.py`,
  `report.py`, `__main__.py`, stubs gerados em `alocacao/v1/`.
- `proto/`, `scripts/gen_proto.py`, `schema.sql`, `Dockerfile`, `docker-compose.yml`.
- `extract.py` e `credentials.py` na raiz para uso manual.
