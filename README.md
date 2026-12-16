# 3ZX — Dashboard de Alocações

Dashboard de gestão de alocações de veículos e motoristas da 3ZX Transportes, agora
consumindo dados reais do microserviço gRPC `alocacao.v1.AlocacaoService`
(repositório `extracao-alocacao`).

## Arquitetura

```
navegador ──HTTP/JSON──> gateway (Python) ──gRPC──> extracao-alocacao:50051 ──> Postgres
```

O navegador não fala gRPC nativo, então um gateway HTTP mínimo (`gateway/`) serve o
`index.html` e expõe `/api/dashboard`, `/api/days`, `/api/status` e `/api/health`
traduzindo as chamadas gRPC. O proto em `proto/alocacao/v1/alocacao.proto` deve ser
copiado de `extracao-alocacao` quando o contrato mudar (os stubs são gerados no build).

## Subir com Docker Compose

Pré-requisito: o stack do `extracao-alocacao` já precisa estar rodando, porque a rede
externa `extracao-alocacao_default` (serviço `app` na porta `50051`) é compartilhada.

```powershell
# na pasta do extracao-alocacao
docker compose up -d

# na pasta do dash-alocacoes
Copy-Item .env.example .env      # opcional; ajuste portas/rede se necessário
docker compose up -d --build
# abra http://localhost:8080
```

Variáveis do gateway e do farol:

| Variável | Padrão | Descrição |
|---|---|---|
| `DASHBOARD_PORT` | `8080` | porta HTTP publicada no host |
| `ALOCACAO_NETWORK` | `extracao-alocacao_default` | rede externa do stack do `extracao-alocacao` |
| `GRPC_TARGET` | `app:50051` | endereço gRPC do serviço |
| `GRPC_API_KEY` | vazio | preencha se o serviço exigir `GRPC_API_KEY` (`x-api-key`) |
| `GRPC_TIMEOUT_SECONDS` | `15` | timeout de cada chamada gRPC |
| `FAROL_ENABLED` | `true` | liga/desliga o envio do farol (false deixa o serviço em espera) |
| `FAROL_MAX_ROWS` | `15` | máximo de linhas na imagem (`0` = todas) |
| `FAROL_WINDOW_PAST_HOURS` | `4` | quantas horas antes da hora atual entram na janela |
| `FAROL_WINDOW_FUTURE_HOURS` | `12` | quantas horas à frente da hora atual entram na janela |
| `FAROL_MENTION_EVERYONE` | `true` | em grupos, menciona todos os participantes (tokens `@numero` no rodapé + `mentioned`) |
| `FAROL_MENTIONED` | vazio | números específicos para o campo `mentioned`, separados por vírgula |
| `WHATSAPP_NUMBER` | `5511931664049` | número de destino (DDI + DDD + número) |
| `EVOLUTION_INSTANCE` | `farol` | nome da instância na Evolution API |
| `EVOLUTION_NETWORK` | `evolution_app_net` | rede externa do stack `../evolution` |
| `EVOLUTION_BASE_URL` | `http://evolution-api:8080` | URL da Evolution dentro do compose |
| `EVOLUTION_API_KEY` | vazio | `AUTHENTICATION_API_KEY` da Evolution (via `.env`) |
| `EVOLUTION_TIMEOUT_SECONDS` | `30` | timeout do envio de mídia |
| `FAROL_INTERVAL_SECONDS` | `1800` | intervalo mínimo entre envios |
| `FAROL_SEND_DELAY_SECONDS` | `60` | espera após a coleta antes de enviar |
| `FAROL_CHECK_SECONDS` | `15` | intervalo de verificação do `GetStatus` |
| `FAROL_RETRY_SECONDS` | `300` | backoff após falha de envio |

Alternativa sem rede externa: rode o dashboard fora do Docker apontando para a porta
publicada, por exemplo `GRPC_TARGET=localhost:50051`.

## Rodar localmente (sem Docker)

```powershell
python -m pip install --user -r requirements-dev.txt
python scripts/gen_proto.py       # gera alocacao/v1/*_pb2*.py
$env:GRPC_TARGET = "localhost:50051"
python -m gateway                 # http://localhost:8080
pytest -q
```

## Endpoints do gateway

- `GET /api/dashboard?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` — payload usado pela
  página: `startDate`, `endDate`, `days` (resumo por dia via `ListDays`), `status` (via
  `GetStatus`) e `loads` (serviços do período via `ListServices`, paginado). Sem
  parâmetros, usa o período do dia atual em Brasília (ou próximo dia com cargas) até o
  último dia disponível. `date=YYYY-MM-DD` continua aceito para um dia único.
- `GET /api/farol.png?start_date=&end_date=` — pré-visualização da imagem do farol
  (PNG 1080px) com as expressas com pendência na janela atual (parâmetros de período são
  opcionais). Serve apenas para teste/consulta; o dashboard não exibe essa imagem.
- `GET /api/days?start_date=&end_date=` — `ListDays` em JSON.
- `GET /api/status` — última atualização, último sucesso, próxima atualização, snapshots e semanas.
- `GET /api/health` — `{"ok": true}` (usado pelo healthcheck).

## Farol no WhatsApp

O serviço `farol` (mesma imagem, `command: python -m gateway.notifier`) gera uma imagem
enxuta com as **cargas expressas que estão com pendência de motorista ou veículo** e
envia via Evolution API para o número configurado.

- Filtro do farol: somente expressas (`transit > 10h` e `< 128h`) **com pendência**
  (cargas totalmente alocadas e apenas atrasadas não entram) cuja **ETA de coleta** está
  na janela de **4h antes até 12h depois** da hora atual (`FAROL_WINDOW_PAST_HOURS=4`,
  `FAROL_WINDOW_FUTURE_HOURS=12`).
- Conteúdo por linha: travel id, rota, tempo até o carregamento, motorista
  (`Sem motorista`, `Falta N` ou `N/N`) e veículo (`OK`/`Sem veículo`). Cores: âmbar
  pendência, vermelho sem veículo/atrasada.
- Frequência: a cada **30 minutos** (`FAROL_INTERVAL_SECONDS=1800`), **1 minuto após**
  uma nova coleta bem-sucedida (`FAROL_SEND_DELAY_SECONDS=60`). O notifier consulta
  `GetStatus` a cada 15s (`FAROL_CHECK_SECONDS`) e persiste o estado em
  `/data/farol-state.json` (volume `farol_state`) para não duplicar envios após restart.
- Falha no envio não marca como enviado; há backoff de 5 min (`FAROL_RETRY_SECONDS`).
- Limite de linhas na imagem: `FAROL_MAX_ROWS` (padrão 15; `0` = sem limite) com rodapé
  indicando quantas ficaram de fora. Sem cargas com pendência na janela, envia a imagem
  com estado vazio e a janela considerada.
- **Menções**: somente quando há cargas com pendência (`farol.total > 0`); com o estado
  vazio (ou atrasadas/alocadas sem pendência) não há menções. Em grupos (`@g.us`) com
  `FAROL_MENTION_EVERYONE=true`, o notifier busca
  os participantes em `GET /group/participants/{instancia}?groupJid=...` e envia a
  legenda com os tokens `@numero` de todos eles **2 linhas em branco abaixo do texto**,
  no campo `mentioned` do `sendMedia` (menção real e destacada pelo WhatsApp; `@all`
  não é suportado pela Evolution API 2.3.7). Para mencionar apenas números específicos,
  preencha `FAROL_MENTIONED` separados por vírgula (tem precedência). Se a lista de
  participantes não puder ser obtida, o farol é enviado sem menções e um aviso fica no
  log.

O compose do dashboard conecta o `farol` à rede externa `evolution_app_net` (stack em
`../evolution`) e fala com `http://evolution-api:8080`. Rede/número/instância/chave são
configuráveis no `.env` (veja `.env.example`; nunca versione o `.env`).

### Parear a instância do WhatsApp

A instância (`EVOLUTION_INSTANCE`, padrão `farol`) precisa estar conectada ao WhatsApp.
Com o stack `../evolution` rodando (porta `127.0.0.1:8081` publicada):

```powershell
# cria a instancia (se ainda nao existir) e salva o QR em farol-qrcode.png
python scripts/evolution_instance.py create --base-url http://localhost:8081

# gera um QR novo e abre a imagem para escanear no WhatsApp (Aparelhos conectados)
python scripts/evolution_instance.py qr --base-url http://localhost:8081 --show

# confere o estado da conexao (esperado: "state": "open")
python scripts/evolution_instance.py status --base-url http://localhost:8081
```

O script lê `EVOLUTION_API_KEY` e `EVOLUTION_INSTANCE` do ambiente ou do `.env`.

### Enviar uma imagem de teste agora

Com a instância conectada (`state: open`), force um envio imediato sem esperar o
agendamento (não altera o estado/intervalo do notifier):

```powershell
# envia para o WHATSAPP_NUMBER configurado
docker compose exec farol python -m gateway.notifier --test

# envia para outro numero (sobrescreve WHATSAPP_NUMBER)
docker compose exec farol python -m gateway.notifier --test --number 5511999999999
```

Para só conferir a imagem sem enviar, abra
`http://localhost:8080/api/farol.png` (aceita `start_date`/`end_date`).

## Regras e mapeamento

- **Carga expressa**: transit time `> 10h` e `< 128h`. Precisa de **2 motoristas**;
  normal precisa de **1**.
- Pendências sinalizadas: sem veículo, sem motorista e expressa com só 1 motorista.
- Lista ordenada por **ETA de coleta** (`eta_collection`, etapa 1 do roteiro), com
  destaque para coletas críticas em até 12h.
- Rota exibida a partir de `steps` (origem = primeira etapa; destinos = demais);
  equipamento mostra as placas alocadas (ex.: cavalo + carreta) e o tipo principal.
- Filtro de período “De / Até” com limites do `ListDays` (todos os dias disponíveis
  coletados pelo microserviço), filtros por tipo/status/busca/ordenação, KPIs e gráficos.
- Indicador de sincronização usa `lastSuccessAt` e `nextRunAt` de `GetStatus`; a página
  atualiza os dados a cada 5 minutos (o backend coleta a cada 15 minutos).
- Botão no cabeçalho alterna tema claro/escuro (inicia pelo tema do sistema e lembra a
  escolha em `localStorage`).
