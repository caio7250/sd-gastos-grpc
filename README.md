# Expense tracking over gRPC

> **Integrantes:** Gabriel Tavares dos Santos, Caio Gabriel Alves de Oliveira,
> Murilo Rodrigues Santos

Sistema de controle de gastos pessoais: interface web em React, API Gateway em
FastAPI e dois microsserviços gRPC sobre PostgreSQL. Tudo roda em serviços
gerenciados do Google Cloud — quatro serviços no Cloud Run e um Cloud SQL,
sem nenhuma máquina virtual.

Trabalhos 1, 2 e 3 de Sistemas Distribuídos.

## Arquitetura

```
   navegador                      Cloud Run (HTTPS gerenciado)
  ┌──────────┐      ┌────────────────────────────────────────────┐
  │  React   │ HTTPS│  web          nginx + build estático       │
  │  (SPA)   ├─────►│   /api  ────────────┐                      │
  └──────────┘      │                     ▼                      │
                    │  gateway      FastAPI · JWT · validação    │
                    │                 JSON ──► protobuf          │
                    │              ┌────────┴────────┐           │
                    │         gRPC │                 │ gRPC      │
                    │              ▼                 ▼           │
                    │  cards  :50052 ◄────────── expenses        │
                    │                 ValidateCard               │
                    └──────────────┬─────────────────┬───────────┘
                                   ▼                 ▼
                              Cloud SQL (PostgreSQL 16)
```

`web` e `gateway` são públicos. `cards` e `expenses` têm URL HTTPS gerenciada
mas exigem um token de identidade: só as contas de serviço com
`roles/run.invoker` entram. É o que garante que o frontend fale apenas com o
Gateway.

| Serviço | Imagem | Acesso | Conta de serviço |
|---|---|---|---|
| `web` | nginx + build do React | público | padrão |
| `gateway` | FastAPI | público | `sd-gateway` |
| `cards` | gRPC | IAM | `sd-cards` |
| `expenses` | gRPC | IAM | `sd-expenses` |

Cada microsserviço conecta ao Cloud SQL com o **seu próprio usuário**
(`cards_app`, `expenses_app`, `gateway_app`), com permissão apenas na sua
tabela. O esquema é aplicado por fora, em `infra/schema.sql`: nenhum serviço
tem permissão de alterá-lo.

## Resiliência

**Retry com backoff.** O Gateway repete uma chamada gRPC que falhou por
transporte (`UNAVAILABLE`, `DEADLINE_EXCEEDED`, `RESOURCE_EXHAUSTED`) até três
vezes, esperando 0,2s e depois 0,4s. Serviços no Cloud Run escalam a partir do
zero, e a primeira chamada depois de um período ocioso pode encontrar a
instância ainda subindo.

**Retry só onde é seguro.** Repetir uma operação que já pode ter sido
executada duplicaria o efeito. `RegisterExpense` leva uma chave de
idempotência (`request_id`) com índice único no banco: reenviar devolve o
gasto já gravado em vez de criar outro. Os demais RPCs são naturalmente
idempotentes.

**Degradação parcial.** Com o serviço de Cartões fora do ar, registrar um
gasto é recusado com `503` — o de Gastos prefere recusar a gravar sem
conferir o cartão — enquanto consultas e totais continuam respondendo.

**Rastreio.** Cada requisição recebe um id, enviado na metadata de toda
chamada gRPC e devolvido em `X-Request-Id`. Os três serviços registram a mesma
operação com o mesmo id, o que permite segui-la no Cloud Logging.

## API

| Método e rota | RPC | Sucesso |
|---|---|---|
| `POST /auth/register` | — | 201 |
| `POST /auth/token` | — | 200 |
| `GET /health` | — | 200 |
| `GET /meta` | — | 200 |
| `GET /cards` | `ListCards` | 200 |
| `POST /cards` | `RegisterCard` | 201, ou 200 se já existia |
| `GET /cards/validate` | `ValidateCard` | 200 |
| `POST /expenses` | `RegisterExpense` → `ValidateCard` | 201 |
| `GET /expenses` | `SearchExpenses` (stream) | 200 |
| `GET /expenses/summary` | `SummaryByGroup` | 200 |
| `PUT /expenses/{id}` | `UpdateExpense` → `ValidateCard` | 200 |
| `DELETE /expenses/{id}` | `DeleteExpense` | 200 |
| `POST /nlu/interpret` | o RPC que o comando pedir | 200 |

Toda rota exceto `/auth/*` e `/health` exige `Authorization: Bearer`. Sem
token: **401**. Payload inválido: **400**.

As senhas são guardadas como hash **Argon2id**; a senha em texto nunca chega
ao banco. Um nome de usuário inexistente gasta o mesmo tempo de verificação
que um existente, para não revelar quais contas existem.

## Deploy

```bash
gcloud auth login
PROJECT=seu-projeto bash infra/deploy.sh
```

Cria Artifact Registry, Cloud SQL, os segredos, as contas de serviço, as
quatro imagens e os quatro serviços do Cloud Run; aplica o esquema e verifica
o resultado. As senhas nascem no Secret Manager e chegam aos contêineres como
variáveis de ambiente montadas a partir dos segredos.

```bash
bash infra/verifica.sh     # confere as URLs públicas
bash infra/apaga-vms.sh    # remove as VMs do trabalho anterior
bash infra/relatorio.sh    # gera o relatório com as URLs reais
```

## Rodando localmente

```bash
docker compose up --build
# http://localhost:8080 — usuário demo, senha demo-password
```

Um contêiner por serviço do Cloud Run, com as mesmas imagens, contra um
PostgreSQL de verdade. Para ver a tolerância a falhas:

```bash
docker compose stop cards      # registrar um gasto passa a dar 503
docker compose start cards     # volta a 201
```

Sem Docker:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r server/requirements.txt -r gateway/requirements.txt \
            -r client/requirements.txt -r requirements-dev.txt
bash generate_stubs.sh
bash run_backend.sh
cd web && npm install && npm run dev
```

## Testes

```bash
python language/period.py
python server/test_services.py
python gateway/test_gateway.py
cd web && npx tsc --noEmit
```

Os testes de serviço sobem os microsserviços em portas efêmeras e conversam
por canais gRPC reais, incluindo o caso do serviço de Cartões fora do ar e o
reenvio com a mesma chave de idempotência.

## Estrutura

```
proto/expenses.proto     contrato: CardService e ExpenseService
gateway/                 API Gateway (FastAPI)
server/                  microsserviços de Cartões e de Gastos
language/                interpretação de linguagem natural
client/                  cliente de terminal
web/                     frontend React
build/                   um Dockerfile por serviço, multi-stage
infra/                   deploy, esquema do banco e verificação
docs/                    relatório, slides e roteiros
```

| Documento | Para quê |
|---|---|
| [`docs/SISTEMA.md`](docs/SISTEMA.md) | o sistema inteiro explicado, com glossário |
| [`docs/APRESENTACAO.md`](docs/APRESENTACAO.md) | roteiro da apresentação, dividido por pessoa |
| [`docs/slides/`](docs/slides/) | os slides, em LaTeX |
| `docs/relatorio.html` | o relatório técnico, gerado em PDF |

Os stubs gerados não são versionados; `generate_stubs.sh` os recria, e nos
contêineres eles nascem num estágio de build que não vai para a imagem final.

## Configuração

| Variável | Onde | Para quê |
|---|---|---|
| `PGHOST` … `PGPASSWORD` | os três serviços | conexão com o Cloud SQL |
| `MANAGED_SCHEMA` | os três serviços | o esquema não é criado pelo serviço |
| `REQUIRE_POSTGRES` | os três serviços | falhar em vez de cair para SQLite |
| `CARDS_ADDR`, `EXPENSES_ADDR` | Gateway, Gastos | URL dos microsserviços |
| `JWT_SECRET` | Gateway | assinatura dos tokens |
| `BOOTSTRAP_USER/PASSWORD` | Gateway | primeira conta, se a tabela estiver vazia |
| `RPC_TIMEOUT`, `RPC_ATTEMPTS` | Gateway | prazo e número de tentativas |
| `ANTHROPIC_API_KEY` | Gateway | opcional; sem ela, interpretação por regras |

Em produção, `PGPASSWORD`, `JWT_SECRET` e `BOOTSTRAP_PASSWORD` vêm do Secret
Manager. O SQLite só é usado quando `PGHOST` está ausente e
`REQUIRE_POSTGRES` desligada — desenvolvimento e testes.
