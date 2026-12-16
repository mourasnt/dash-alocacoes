# Unificar projeto (extracao-alocacao + dash-alocacoes) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consolidar `extracao-alocacao` e `dash-alocacoes` em um único repositório e um único stack Docker Compose, mantendo Evolution externo.

**Architecture:** O repo `dash-alocacoes` passa a conter os pacotes `alocacao/` (coletor + gRPC + Postgres) e `gateway/` (HTTP + dashboard + farol), um proto único, um Dockerfile multi-stage (`app`, `gateway`) e um compose único com `postgres`, `app`, `dashboard` e `farol`; só `evolution_app_net` permanece externa.

**Tech Stack:** Python 3.12, FastAPI/HTTP stdlib gateway, gRPC/protobuf, Postgres 16, Pillow, Docker Compose, pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-unificar-projeto-design.md`

## Global Constraints

- `.env`, `output/`, `alocacao/v1/*_pb2*.py`, `farol-qrcode.png` nunca versionados.
- Não alterar o stack `evolution` nem a rede `evolution_app_net`.
- Preservar os volumes existentes: `extracao-alocacao_pgdata` (Postgres) e `dash-alocacoes_farol_state` (farol).
- Manter portas publicadas `8080` (dashboard) e `50051` (gRPC, host configurável via `GRPC_PORT`).
- Única rede externa no compose unificado: `evolution_app_net`.
- Manter regras e comportamento do dashboard, coletor, gRPC e farol.

## Review Focus

- Segredos atuais dos dois `.env` combinados no `.env` único e ausentes do git.
- Nenhuma referência remanescente à rede externa `extracao-alocacao_default` ou ao compose antigo.
- Stubs `alocacao/v1` gerados dentro do build para os dois alvos (`app` e `gateway`).
- Volume Postgres apontando para `extracao-alocacao_pgdata` (dados atuais preservados).
- Containers antigos derrubados antes de subir o stack unificado (evitar conflito de portas 8080/50051).

---

### Task 1: Consolidar código, testes e dependências no repo `dash-alocacoes`

**Files:**
- Create/copy: `alocacao/` (de `../extracao-alocacao/alocacao/`, sem `v1/`), `schema.sql`, `extract.py`, `credentials.py`, `docs/design.md`
- Create/copy: `tests/test_collector.py`, `tests/test_config.py`, `tests/test_report.py`, `tests/test_server.py`
- Modify: `requirements.txt`, `requirements-dev.txt`, `.gitignore`, `.dockerignore`
- Verify: `proto/alocacao/v1/alocacao.proto` e `scripts/gen_proto.py` já idênticos aos do `extracao-alocacao`

**Interfaces:**
- Produces: pacote `alocacao` importável na raiz e stubs `alocacao.v1.*` gerados por `python scripts/gen_proto.py`; `gateway` segue importando `alocacao.v1`.

- [ ] **Step 1: Copiar fontes e testes do extracao-alocacao**

```powershell
$src = "C:\Users\willian.moura_3zx\Desktop\extracao-alocacao"
Copy-Item "$src\alocacao\*.py" ".\alocacao\" -Force
Copy-Item "$src\schema.sql", "$src\extract.py", "$src\credentials.py" . -Force
Copy-Item "$src\docs\design.md" ".\docs\design.md" -Force
Copy-Item "$src\tests\test_collector.py", "$src\tests\test_config.py", "$src\tests\test_report.py", "$src\tests\test_server.py" ".\tests\" -Force
```

- [ ] **Step 2: Unificar dependências**

`requirements.txt`:
```
httpx>=0.27
pyotp>=2.9
keyring>=25
psycopg[binary,pool]>=3.2
grpcio>=1.66
grpcio-reflection>=1.66
grpcio-health-checking>=1.66
protobuf>=5.26
Pillow>=10.4
```

`requirements-dev.txt`:
```
-r requirements.txt
grpcio-tools>=1.66
pytest>=8
```

- [ ] **Step 3: Atualizar `.gitignore` e `.dockerignore`**

Adicionar ao `.gitignore`: `output/`, `alocacao/v1/*_pb2.py`, `alocacao/v1/*_pb2_grpc.py`, `alocacao/v1/*_pb2.pyi`, `alocacao/v1/*_pb2_grpc.pyi`.

Atualizar `.dockerignore` para ignorar `.git`, `.env`, `alocacao/v1`, `tests`, `docs`, `output`, `__pycache__`, `*.pyc`, `.pytest_cache`, `farol-qrcode.png`.

- [ ] **Step 4: Rodar testes no repo unificado**

Run:
```powershell
python scripts/gen_proto.py
python -m pytest tests -q
```
Expected: todos os testes (gateway + farol + alocacao) passando.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: consolida microservico de alocacao no repo do dashboard"
```

---

### Task 2: Dockerfile multi-stage e docker-compose unificado

**Files:**
- Modify: `Dockerfile`, `docker-compose.yml`

- [ ] **Step 1: Reescrever `Dockerfile` com alvos `app` e `gateway`**

Estrutura: estágio `proto-builder` gera `alocacao/v1`; estágio base instala `requirements.txt` e copia stubs; alvo `app` copia `alocacao/` + `schema.sql`, `USER nobody`, `CMD ["python", "-m", "alocacao"]`; alvo `gateway` instala `fonts-dejavu-core`, copia `gateway/` + `index.html`, cria `/data` com owner `nobody:nogroup`, `USER nobody`, `EXPOSE 8080`, `CMD ["python", "-m", "gateway"]`.

- [ ] **Step 2: Reescrever `docker-compose.yml` com os 4 serviços**

- `postgres`: `postgres:16-alpine`, env `POSTGRES_DB/USER/PASSWORD`, volume `pgdata:/var/lib/postgresql/data`, healthcheck `pg_isready`, sem porta no host.
- `app`: `build: {context: ., target: app}`, env `DATABASE_URL`, `ENVIOS_*`, `POLL_INTERVAL_SECONDS`, `GRPC_PORT: 50051`, `GRPC_API_KEY`, `RETENTION_DAYS`, `ports: ["${GRPC_PORT:-50051}:50051"]`, `depends_on: postgres: condition: service_healthy`, healthcheck gRPC na 50051.
- `dashboard`: `build: {context: ., target: gateway}`, env `GRPC_TARGET: ${GRPC_TARGET:-app:50051}`, `GRPC_API_KEY`, `GRPC_TIMEOUT_SECONDS`, `FAROL_MAX_ROWS`, `FAROL_WINDOW_PAST_HOURS`, `FAROL_WINDOW_FUTURE_HOURS`, `PORT: 8080`, `ports: ["${DASHBOARD_PORT:-8080}:8080"]`, healthcheck `/api/health`.
- `farol`: mesma build/target do gateway, `command: ["python", "-m", "gateway.notifier"]`, env de gRPC/farol/Evolution (como antes), `FAROL_STATE_PATH: /data/farol-state.json`, `volumes: [farol_state:/data]`, networks `default` + `evolution`.
- Redes: default implícita; `evolution: external: true, name: ${EVOLUTION_NETWORK:-evolution_app_net}`.
- Volumes explícitos: `pgdata: name: extracao-alocacao_pgdata`; `farol_state: name: dash-alocacoes_farol_state`.

- [ ] **Step 3: Validar sintaxe/renderização do compose**

Run: `docker compose config`
Expected: configuração válida sem referências a `extracao-alocacao_default`.

- [ ] **Step 4: Commit**

```bash
git add Dockerfile docker-compose.yml .dockerignore .gitignore requirements.txt requirements-dev.txt
git commit -m "build: compose unico com postgres, grpc, dashboard e farol"
```

---

### Task 3: Env único e documentação

**Files:**
- Modify: `.env.example`, `README.md`
- Create local (não versionado): `.env` combinando os dois `.env` atuais

- [ ] **Step 1: Unificar `.env.example`**

Combinar variáveis do coletor/gRPC (`ENVIOS_USER/PASSWORD/TOTP_SECRET`, `POSTGRES_*`, `POLL_INTERVAL_SECONDS`, `GRPC_PORT`, `GRPC_API_KEY`, `RETENTION_DAYS`) com as do gateway/farol (`DASHBOARD_PORT`, `GRPC_TARGET`, `GRPC_TIMEOUT_SECONDS`, `FAROL_*`, `WHATSAPP_NUMBER`, `EVOLUTION_*`), sem `ALOCACAO_NETWORK`. Manter placeholders e comentários de que `.env` não vai para o git.

- [ ] **Step 2: Combinar `.env` local**

Copiar valores reais dos dois `.env` existentes para o `.env` único da raiz (segredos nunca impressos no chat/log), mantendo `EVOLUTION_BASE_URL=http://evolution-api:8080`, `GRPC_TARGET=app:50051`, `WHATSAPP_NUMBER` atual e variáveis farol.

- [ ] **Step 3: Reescrever `README.md` como doc do projeto único**

Seções: visão geral/arquitetura única, subir com `docker compose up -d --build`, variáveis, API gRPC (conteúdo do README do extracao-alocacao), endpoints do gateway, farol/pareamento/envio de teste, CLI `extract.py`, rodar localmente e testes.

- [ ] **Step 4: Commit**

```bash
git add .env.example README.md
git commit -m "docs: documenta projeto unico e env combinado"
```

---

### Task 4: Migrar runtime para o stack único e validar

**Files:** nenhum arquivo novo; operação Docker local.

- [ ] **Step 1: Derrubar stacks antigos sem remover volumes**

Run:
```powershell
docker compose -f C:\Users\willian.moura_3zx\Desktop\extracao-alocacao\docker-compose.yml down
docker compose -f C:\Users\willian.moura_3zx\Desktop\dash-alocacoes\docker-compose.yml down
```
Expected: containers `extracao-alocacao-*` e `dash-alocacoes-*` removidos; `evolution-*` intactos; volumes `extracao-alocacao_pgdata` e `dash-alocacoes_farol_state` preservados.

- [ ] **Step 2: Subir o stack unificado**

Run, na raiz `dash-alocacoes`:
```powershell
docker compose up -d --build
docker compose ps
```
Expected: `postgres`, `app`, `dashboard`, `farol` up; postgres/app/dashboard healthy.

- [ ] **Step 3: Validar serviços**

Run:
```powershell
curl.exe -s http://localhost:8080/api/health
curl.exe -s http://localhost:8080/api/status
curl.exe -s -o "$env:TEMP\farol-unificado.png" -w "%{http_code} %{content_type}" http://localhost:8080/api/farol.png
docker compose logs app --tail 20
docker compose logs farol --tail 20
```
Expected: health `{"ok": true}`; `/api/status` com `lastSuccessAt`; preview PNG 200; app coletando (logs de snapshot/ciclo) usando o volume Postgres existente; farol conectado ao `app` e à Evolution sem erros.

- [ ] **Step 4: Rodar testes no repo final**

Run: `python -m pytest tests -q`
Expected: todos passando.

- [ ] **Step 5: Commit final se houver ajustes**

```bash
git add -A
git status --short
```

---

### Task 5: Publicar repo único e remover repo `extracao-alocacao`

**Files:** remoto GitHub.

- [ ] **Step 1: Push do repo unificado**

```powershell
git push origin main
git ls-remote origin refs/heads/main
git rev-parse HEAD
```
Expected: SHAs iguais e `git status` limpo.

- [ ] **Step 2: Remover repositório `extracao-alocacao` do GitHub**

Via API GitHub autenticada pelos credentials do git (`DELETE https://api.github.com/repos/mourasnt/extracao-alocacao`, sem imprimir token). Confirmar 204/404; não apagar a pasta local.
