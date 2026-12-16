# 3ZX — Alocação

Projeto único com:

- **coletor + gRPC** (`alocacao/`): consulta a página semanal de roteirização do
  `envios.adminml.com`, guarda o histórico de alocações no Postgres e expõe o serviço
  gRPC `alocacao.v1.AlocacaoService`;
- **gateway + dashboard** (`gateway/`): serve o `index.html` e traduz chamadas gRPC em
  HTTP/JSON;
- **farol**: gera e envia via WhatsApp (Evolution API) a imagem das cargas expressas com
  pendência;
- **CLI** (`extract.py`): extrações manuais em CSV/JSON.

## Arquitetura

```
navegador ──HTTP/JSON──> dashboard (gateway:8080) ──gRPC──> app (alocacao:50051) ──> postgres
                                                             ▲
farol (gateway.notifier) ────── gRPC ────────────────────────┘
   └── Evolution API (stack externo, rede evolution_app_net) ──> WhatsApp
```

O `proto` fica em `proto/alocacao/v1/alocacao.proto` e os stubs são gerados no build
(`scripts/gen_proto.py`).

## Subir com Docker Compose

Pré-requisito: o stack `../evolution` rodando e conectado à rede `evolution_app_net`
(usada somente pelo `farol`).

```powershell
Copy-Item .env.example .env    # preencha credenciais e segredos
docker compose up -d --build
docker compose ps
# dashboard: http://localhost:8080
# gRPC:      localhost:50051
```

Serviços do compose único:

| Serviço | Descrição |
|---|---|
| `postgres` | Postgres 16, volume `pgdata` (`extracao-alocacao_pgdata`), sem porta no host |
| `app` | coletor + gRPC na porta 50051, healthcheck gRPC, coleta no boot e a cada `POLL_INTERVAL_SECONDS` |
| `dashboard` | gateway HTTP na porta 8080, healthcheck `/api/health` |
| `farol` | notifier do WhatsApp (`python -m gateway.notifier`), volume `farol_state`, redes padrão + `evolution_app_net` |

Rede interna padrão do compose entre os quatro serviços; única rede externa:
`evolution_app_net`.

Principais variáveis (o `.env` não vai para o git):

| Variável | Padrão | Descrição |
|---|---|---|
| `DASHBOARD_PORT` | `8080` | porta HTTP publicada no host |
| `GRPC_TARGET` | `app:50051` | endereço gRPC usado pelo gateway/farol |
| `GRPC_PORT` | `50051` | porta gRPC publicada no host |
| `GRPC_API_KEY` | vazio | se definido, exige `x-api-key` (health não exige) |
| `GRPC_TIMEOUT_SECONDS` | `15` | timeout de cada chamada gRPC |
| `ENVIOS_USER` / `ENVIOS_PASSWORD` / `ENVIOS_TOTP_SECRET` | — | credenciais Okta (ou `ENVIOS_*_FILE` para Docker secrets) |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `alocacao` / `alocacao` / `alocacao` | banco |
| `POLL_INTERVAL_SECONDS` | `900` | intervalo entre ciclos de coleta |
| `RETENTION_DAYS` | `0` | `0` = manter tudo; senão apaga execuções antigas |
| `FAROL_ENABLED` | `true` | liga/desliga o envio do farol |
| `FAROL_MAX_ROWS` | `15` | máximo de linhas na imagem (`0` = todas) |
| `FAROL_WINDOW_PAST_HOURS` | `4` | horas antes da hora atual na janela do farol |
| `FAROL_WINDOW_FUTURE_HOURS` | `12` | horas à frente da hora atual na janela do farol |
| `FAROL_MENTION_EVERYONE` | `true` | em grupos, menciona todos os participantes quando há pendência |
| `FAROL_MENTIONED` | vazio | números específicos para `mentioned`, separados por vírgula |
| `WHATSAPP_NUMBER` | `5511931664049` | número/grupo de destino |
| `EVOLUTION_INSTANCE` | `farol` | instância na Evolution API |
| `EVOLUTION_NETWORK` | `evolution_app_net` | rede externa do stack `../evolution` |
| `EVOLUTION_BASE_URL` | `http://evolution-api:8080` | URL da Evolution dentro do compose |
| `EVOLUTION_API_KEY` | vazio | `AUTHENTICATION_API_KEY` da Evolution |
| `EVOLUTION_TIMEOUT_SECONDS` | `30` | timeout do envio de mídia |
| `FAROL_INTERVAL_SECONDS` | `1800` | intervalo mínimo entre envios |
| `FAROL_SEND_DELAY_SECONDS` | `60` | espera após a coleta antes de enviar |
| `FAROL_CHECK_SECONDS` | `15` | intervalo de verificação do `GetStatus` |
| `FAROL_RETRY_SECONDS` | `300` | backoff após falha de envio |

## API gRPC (`alocacao.v1.AlocacaoService`)

Proto em `proto/alocacao/v1/alocacao.proto`, com reflexão habilitada:

```bash
grpcurl -plaintext localhost:50051 alocacao.v1.AlocacaoService/GetStatus

grpcurl -plaintext -d '{"start_date":"2026-12-14","end_date":"2026-12-20"}' \
  localhost:50051 alocacao.v1.AlocacaoService/ListDays

grpcurl -plaintext -d '{"date":"2026-12-15","vehicle_allocated":false,"page_size":20}' \
  localhost:50051 alocacao.v1.AlocacaoService/ListServices

grpcurl -plaintext -d '{"travel_id":"84134114"}' \
  localhost:50051 alocacao.v1.AlocacaoService/GetServiceHistory
```

Com `GRPC_API_KEY` definida, acrescente `-H 'x-api-key: <chave>'`.

- `GetStatus` — última coleta (status/erro), último sucesso, próxima coleta, snapshots e
  cobertura de semanas/dias.
- `ListDays` — resumo por dia (serviços, ambos alocados, só motorista, só veículo, sem
  alocação, motoristas/veículos travados). Datas `YYYY-MM-DD`, opcionais.
- `ListServices` — último estado por serviço, filtros `date` ou
  `start_date`/`end_date`, `carrier`, `facility`, `driver_allocated`,
  `vehicle_allocated`, `locked`, `page_size` (padrão 100, máx 1000) e `page_token`.
  Cada `Service` traz `steps` (`facility`, `eta`, `etd`, `transit_time` em `HH:MM`),
  `transit_time_hours`, `eta_collection` (ISO 8601 da coleta na origem) e
  `recommended_drivers` (2 para expressa, 1 caso contrário).
- `GetServiceHistory` — snapshots de um serviço (`travel_id` ou `service_id`, datas
  opcionais), mais recentes primeiro, paginado.

### Como funciona o coletor

- Login Okta em HTTP puro (usuário → TOTP → senha), sessão reaproveitada entre ciclos;
  TOTP gerado somente em login novo.
- Lê as abas de semana e consulta a API por semana (blocos de até 10 dias). Cada ciclo
  grava um snapshot por serviço.
- Tabelas: `poll_runs` (execuções) e `service_snapshots` (histórico; estado atual =
  último snapshot por data/travel_id). Schema em `schema.sql`, aplicado no boot.
- Falha de login/semana vira `partial`/`error` em `poll_runs` sem derrubar o serviço; o
  próximo ciclo tenta de novo.

## Endpoints do gateway

- `GET /api/dashboard?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` — payload usado pela
  página: `startDate`, `endDate`, `days`, `status` e `loads`. Sem parâmetros, usa o
  período do dia atual em Brasília (ou próximo dia com cargas) até o último dia
  disponível. `date=YYYY-MM-DD` continua aceito para um dia único.
- `GET /api/farol.png?start_date=&end_date=` — pré-visualização PNG 1080px do farol com
  as expressas com pendência na janela atual.
- `GET /api/days?start_date=&end_date=` — `ListDays` em JSON.
- `GET /api/status` — última atualização, último sucesso, próxima atualização, snapshots
  e semanas.
- `GET /api/health` — `{"ok": true}`.

## Farol no WhatsApp

O serviço `farol` gera uma imagem enxuta com as **cargas expressas com pendência de
motorista ou veículo** e envia via Evolution API.

- Filtro: somente expressas (`transit > 10h` e `< 128h`) com pendência (totalmente
  alocadas e apenas atrasadas não entram) cuja ETA de coleta está na janela de 4h antes
  até 12h depois da hora atual.
- Conteúdo por linha: travel id, rota, tempo até o carregamento, motorista
  (`Sem motorista`, `Falta N` ou `N/N`) e veículo (`OK`/`Sem veículo`).
- Frequência: a cada 30 minutos (`FAROL_INTERVAL_SECONDS=1800`), 1 minuto após uma nova
  coleta bem-sucedida (`FAROL_SEND_DELAY_SECONDS=60`). Estado persistido em
  `/data/farol-state.json` (volume `farol_state`) para não duplicar envios após restart.
- Falha no envio não marca como enviado; backoff de 5 min (`FAROL_RETRY_SECONDS`).
- Limite de linhas: `FAROL_MAX_ROWS` (padrão 15; `0` = sem limite) com rodapé indicando
  quantas ficaram de fora. Sem pendências, envia a imagem com estado vazio.
- **Menções**: somente quando há cargas com pendência (`farol.total > 0`). Em grupos
  (`@g.us`) com `FAROL_MENTION_EVERYONE=true`, busca os participantes em
  `GET /group/participants/{instancia}?groupJid=...` e envia os tokens `@numero`
  **2 linhas em branco abaixo do texto**, no campo `mentioned` do `sendMedia` (`@all`
  não é suportado pela Evolution API 2.3.7). `FAROL_MENTIONED` tem precedência para
  números específicos.

### Parear a instância do WhatsApp

Com o stack `../evolution` rodando (porta `127.0.0.1:8081` publicada):

```powershell
python scripts/evolution_instance.py create --base-url http://localhost:8081
python scripts/evolution_instance.py qr --base-url http://localhost:8081 --show
python scripts/evolution_instance.py status --base-url http://localhost:8081
```

O script lê `EVOLUTION_API_KEY` e `EVOLUTION_INSTANCE` do ambiente ou do `.env`.

### Enviar uma imagem de teste agora

Com a instância conectada (`state: open`):

```powershell
docker compose exec farol python -m gateway.notifier --test
docker compose exec farol python -m gateway.notifier --test --number 5511999999999
```

Para só conferir a imagem sem enviar: `http://localhost:8080/api/farol.png`.

## Regras e mapeamento do dashboard

- **Carga expressa**: transit time `> 10h` e `< 128h`; precisa de 2 motoristas (normal
  precisa de 1).
- Pendências sinalizadas: sem veículo, sem motorista e expressa com só 1 motorista.
- Lista ordenada por ETA de coleta (`eta_collection`, etapa 1 do roteiro), com destaque
  para coletas críticas em até 12h.
- Rota exibida a partir de `steps` (origem = primeira etapa; destinos = demais);
  equipamento mostra as placas alocadas e o tipo principal.
- Filtro de período “De / Até” com limites do `ListDays`, filtros por
  tipo/status/busca/ordenação, KPIs e gráficos.
- Indicador de sincronização usa `lastSuccessAt` e `nextRunAt` de `GetStatus`; a página
  atualiza a cada 5 minutos.
- Botão no cabeçalho alterna tema claro/escuro (lembra a escolha em `localStorage`).

## CLI manual (`extract.py`)

```powershell
python -m pip install --user -r requirements.txt
python extract.py --setup                      # credenciais no Windows Credential Manager
python extract.py                              # todas as semanas -> JSON + CSV em ./output
python extract.py --day 2026-12-21
python extract.py --week 2026-12-21
python extract.py --summary
```

Saída: `output/alocacao_AAAAMMDD_HHMMSS.json` e `.csv` (UTF-8 com BOM). Alternativa ao
keyring: variáveis `ENVIOS_USER`, `ENVIOS_PASSWORD`, `ENVIOS_TOTP_SECRET`.

## Rodar localmente (sem Docker)

```powershell
python -m pip install --user -r requirements-dev.txt
python scripts/gen_proto.py       # gera alocacao/v1/*_pb2*.py
python -m pytest tests -q
$env:GRPC_TARGET = "localhost:50051"
python -m gateway                 # http://localhost:8080
python -m alocacao                # requer DATABASE_URL e credenciais no ambiente
```

## Segurança

- Nunca commite `.env` nem segredos. Em Docker, prefira Docker secrets (`*_FILE`).
- `.env`, `output/`, stubs gerados e `farol-qrcode.png` são ignorados pelo git.
