# Unificar `extracao-alocacao` e `dash-alocacoes` em um único projeto

## Intenção

Hoje o sistema está partido em dois repositórios e dois stacks Docker:

- `extracao-alocacao`: coletor Okta + Postgres + serviço gRPC `alocacao.v1.AlocacaoService`
  (`app:50051`), com compose próprio (`postgres`, `app`) e rede `extracao-alocacao_default`.
- `dash-alocacoes`: gateway HTTP/JSON (`dashboard` na porta 8080) + `farol` (notifier
  WhatsApp), que depende da rede externa `extracao-alocacao_default` e da rede externa
  `evolution_app_net`.

O objetivo é ter um único repositório, um único `.env`, um único Dockerfile e um único
`docker-compose.yml` subindo todo o sistema, exceto o stack `evolution` (que continua
externo).

## Decisões aprovadas

- Repositório único: `dash-alocacoes` (remover o repositório `extracao-alocacao` do
  GitHub depois do push; sem renomear o repo nem a pasta local).
- Layout na raiz do repo:
  - `alocacao/` — coletor, banco e servidor gRPC (código vindo do `extracao-alocacao`);
  - `gateway/` — gateway HTTP, dashboard e farol (código atual do `dash-alocacoes`);
  - `proto/` — um único contrato (os dois protos atuais são idênticos);
  - `scripts/` — `gen_proto.py` e `evolution_instance.py`;
  - `tests/` — testes dos dois lados (`test_collector`, `test_config`, `test_report`,
    `test_server`, `test_gateway`, `test_farol`, `test_notifier`);
  - `schema.sql`, `extract.py`, `credentials.py`, `index.html`, `docs/design.md`;
  - um `README.md`, um `.env.example` e um `.env` local não versionado.
- Um `Dockerfile` multi-stage com alvo `app` (gRPC/coletor) e alvo `gateway`
  (dashboard/farol), compartilhando o estágio `proto-builder`.
- Um `requirements.txt` unificado (união das dependências) e um `requirements-dev.txt`.
- Um `docker-compose.yml` com serviços:
  - `postgres` (postgres:16-alpine, volume `pgdata`, healthcheck, sem porta no host);
  - `app` (build alvo `app`, depende do postgres saudável, healthcheck gRPC, publica
    `${GRPC_PORT:-50051}`);
  - `dashboard` (build alvo `gateway`, publica `${DASHBOARD_PORT:-8080}`, healthcheck HTTP);
  - `farol` (mesma imagem do gateway, `command: python -m gateway.notifier`, volume
    `farol_state`, conectado também à rede externa `evolution_app_net`).
- Rede interna padrão do compose entre `postgres`, `app`, `dashboard` e `farol`; única
  rede externa: `evolution_app_net` (para o farol). A rede externa
  `extracao-alocacao_default` deixa de existir no compose.
- `GRPC_TARGET` padrão do dashboard/farol: `app:${GRPC_PORT:-50051}`.
- Preservar dados e estado atuais:
  - volume `pgdata` com nome explícito `extracao-alocacao_pgdata` (volume já existente);
  - volume `farol_state` mantém o nome do projeto compose `dash-alocacoes`
    (`dash-alocacoes_farol_state`);
  - segredos atuais dos dois `.env` são combinados no `.env` único da raiz (ignorado pelo
    git).
- Subida final: `docker compose down` nos dois stacks antigos, subir o compose unificado
  com `docker compose up -d --build`, validar dashboard, gRPC, coleta e farol (`--test`).

## Não-objetivos

- Não alterar o stack `evolution` nem suas configurações.
- Não mudar regras do dashboard, do farol, do coletor ou do contrato gRPC.
- Não migrar histórico de commits entre os repositórios (o `extracao-alocacao` tem apenas
  o commit inicial recém-criado).

## Riscos e cuidados

- Não commitar `.env` nem `output/`, `alocacao/v1/*_pb2*.py`, `farol-qrcode.png`.
- Durante a troca de stacks há uma breve indisponibilidade; o `app` coleta imediatamente
  no boot e o dashboard volta em seguida.
- Remover o repositório `extracao-alocacao` do GitHub somente depois de confirmar que o
  push único contém todos os arquivos e que o compose unificado está funcionando.
