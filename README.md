# 3ZX — Dashboard de Alocações (mock)

Mock visual do dashboard de gestão de alocações de veículos e motoristas da 3ZX Transportes, com dados fictícios. Feito para validar layout e regras antes de ligar no backend.

## Como abrir

É um HTML único, sem build:

```bash
python3 -m http.server 8000
# abra http://localhost:8000
```

Ou simplesmente abra o `index.html` no navegador.

## Regras refletidas no mock

- **Carga expressa**: transit time `> 10h` e `< 128h`. Precisa de **2 motoristas**.
- **Carga normal**: demais casos. Precisa de **1 motorista**.
- Pendências sinalizadas: sem veículo, sem motorista e expressa com só 1 motorista (falta 1).
- Lista ordenada por **ETA de coleta** (agendamento na origem), com destaque para coletas críticas em até 12h.
- KPIs, gráficos (saúde das alocações, pendências por tipo, coletas por janela de ETA, normais × expressas) e filtros por tipo/status/período e busca.

## Integração com o backend (próximo passo)

O microsserviço já grava no banco, a cada 15 minutos, as rotas da semana com: `travel_id`, origem, destinos (um ou mais), transit time, veículos alocados, motoristas alocados e ETA de origem. Para sair do mock, basta trocar o array de cargas fictícias no `index.html` pela resposta de um endpoint que devolva esses campos, mantendo a classificação expressa/normal e o cálculo de pendências no front ou no back.
