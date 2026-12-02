# O sistema, de ponta a ponta

Este documento existe para que os três consigam responder qualquer pergunta
sobre o trabalho, mesmo sobre a parte que não escreveram. Dá para ler em
vinte minutos. O roteiro da apresentação está em
[APRESENTACAO.md](APRESENTACAO.md).

---

## 1. O que o sistema faz

É um controle de gastos pessoais. A pessoa cadastra os cartões que usa e
lança os gastos em cada um; o sistema soma, agrupa e mostra em gráficos.

Duas regras do domínio explicam quase todas as decisões de projeto:

- **Cartão é a dupla nome + método.** "Nubank" no crédito e "Nubank" no
  débito são dois registros diferentes, porque têm fatura e limite
  diferentes.
- **Todo gasto aponta para um cartão que existe.** Não dá para lançar um
  gasto num cartão que nunca foi cadastrado.

Essa segunda regra é o que obriga um microsserviço a falar com o outro, e é
dali que sai quase tudo que a gente mostra sobre sistemas distribuídos.

---

## 2. Glossário

Os termos que vão aparecer na apresentação e nas perguntas.

**RPC** — *remote procedure call*, chamada de procedimento remoto. A ideia é
chamar uma função que roda em outra máquina como se fosse local:
`stub.ValidateCard(pedido)`. Quem chama não escreve socket nem HTTP; a
biblioteca cuida disso.

**gRPC** — a implementação de RPC do Google, que roda sobre HTTP/2. É o que
usamos entre o Gateway e os microsserviços, e entre os dois microsserviços.

**Protocol Buffers** (ou *protobuf*) — o formato binário que o gRPC usa para
as mensagens. O contrato fica num arquivo `.proto`, e um compilador gera o
código Python a partir dele. Vantagem sobre JSON: a mensagem é bem menor e o
contrato é verificado quando o código é gerado, não em produção.

**Stub** — o código gerado a partir do `.proto`. `expenses_pb2.py` tem as
mensagens; `expenses_pb2_grpc.py` tem o cliente e o servidor. Não são
versionados: `generate_stubs.sh` os recria.

**Stream** — um RPC que devolve vários resultados em sequência, em vez de um
só. `SearchExpenses` é assim: o servidor manda gasto por gasto.

**API Gateway** — o serviço que fica na frente dos microsserviços. É a única
porta de entrada do backend: autentica, valida, traduz JSON em protobuf,
chama quem precisa e devolve JSON. O frontend não conhece os microsserviços.

**Microsserviço** — um serviço pequeno, com uma responsabilidade e os seus
próprios dados. Aqui são dois: Cartões e Gastos.

**Contêiner** e **imagem** — a imagem é o sistema de arquivos empacotado com
a aplicação e as dependências; o contêiner é a imagem rodando. Quem descreve
a imagem é o `Dockerfile`.

**Cloud Run** — serviço do Google que roda contêineres sem você gerenciar
máquina. Ele dá uma URL HTTPS, cuida do certificado, sobe mais instâncias
quando chega carga e desce para zero quando não chega nada.

**h2c** — HTTP/2 em texto claro, sem TLS. É assim que o Cloud Run fala com o
nosso contêiner gRPC: o TLS termina na borda do Google, e lá dentro a
conversa é h2c. É para isso que serve a opção `--use-http2` no deploy.

**Cloud SQL** — o PostgreSQL gerenciado do Google. Backup, atualização de
versão e disponibilidade são com eles.

**IAM** — o sistema de permissões do Google Cloud. Quem pode fazer o quê.

**Conta de serviço** (*service account*) — a "identidade" de um serviço, para
o IAM. Cada um dos nossos quatro serviços tem a sua, e as permissões são
dadas a ela, não a uma pessoa.

**`roles/run.invoker`** — a permissão de chamar um serviço do Cloud Run.
Quem não tem recebe 403 antes mesmo de a requisição chegar ao contêiner.

**Token de identidade** — um JWT assinado pelo Google que um serviço anexa à
chamada para provar quem é. É diferente do nosso JWT de login.

**Secret Manager** — onde ficam as senhas. O Cloud Run as entrega ao
contêiner como variável de ambiente, sem que elas passem por arquivo nem por
argumento de linha de comando.

**Artifact Registry** — onde ficam as imagens Docker do projeto.

**nginx** — servidor web. No nosso caso ele faz duas coisas: entrega os
arquivos estáticos do React e encaminha tudo que começa com `/api` para o
Gateway (isso se chama *proxy reverso*).

**SPA** — *single page application*. O React monta a interface no navegador e
troca de tela sem recarregar a página; os dados vêm por chamadas à API.

**JWT** — o token que o Gateway devolve no login e que o navegador manda de
volta em `Authorization: Bearer ...` a cada requisição.

**Argon2id** — o algoritmo que transforma a senha num hash. É de mão única:
dá para conferir uma senha, não dá para recuperar a original.

**Pool de conexões** — um conjunto de conexões com o banco, reaproveitadas
entre as requisições. Abrir conexão é caro; e ter uma só, protegida por
trava, serializa tudo.

**Idempotência** — a propriedade de uma operação que, repetida com os mesmos
dados, dá o mesmo resultado sem efeito extra. Apagar é idempotente por
natureza; registrar não é — por isso a gente teve que tornar.

**Retry com backoff** — repetir uma chamada que falhou, esperando um pouco
mais a cada tentativa.

**Degradação parcial** — quando um pedaço do sistema cai e o resto continua
servindo, em vez de tudo parar.

---

## 3. As quatro peças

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
                    │  cards  ◄───────────────── expenses        │
                    │                 ValidateCard               │
                    └──────────────┬─────────────────┬───────────┘
                                   ▼                 ▼
                              Cloud SQL (PostgreSQL 16)
```

| Serviço | O que é | Público? |
|---|---|---|
| `web` | nginx servindo o build do React, e proxy de `/api` | sim |
| `gateway` | FastAPI: autenticação, validação, tradução | sim |
| `cards` | servidor gRPC: cadastro e validação de cartões | não, exige token |
| `expenses` | servidor gRPC: gastos, buscas e totais | não, exige token |

`cards` e `expenses` **têm** URL HTTPS gerenciada — o enunciado pede essa
tabela de URLs —, mas foram implantados com `--no-allow-unauthenticated`.
Quem chamar sem um token de identidade válido leva 403 do próprio Cloud Run.
É isso que garante, na nuvem, a regra de que o frontend só fala com o
Gateway.

---

## 4. O caminho de uma requisição

Lançar um gasto, do clique até o banco:

1. O React faz `POST /api/expenses` com o JSON do formulário e o cabeçalho
   `Authorization: Bearer <jwt>`.
2. O nginx do serviço `web` vê o prefixo `/api` e encaminha para o Gateway.
   Ele reescreve o cabeçalho `Host`, porque o Cloud Run decide qual serviço
   atende olhando justamente esse cabeçalho.
3. O Gateway confere o JWT. Sem token ou com token inválido: **401**.
4. O Gateway valida o corpo com Pydantic: produto não vazio, valor maior que
   zero, categoria conhecida, data no formato certo. Se falhar: **400**.
5. O Gateway gera um identificador para a requisição, monta a mensagem
   protobuf `RegisterExpenseRequest` — incluindo esse identificador como
   chave de idempotência — e chama `RegisterExpense` no serviço de Gastos,
   por gRPC, anexando um token de identidade do Google.
6. Gastos verifica se já existe um gasto com aquela chave. Se existir,
   devolve o que já está gravado e para por aí.
7. Gastos chama `ValidateCard` no serviço de Cartões, de novo por gRPC, para
   saber se o cartão existe. Se não existir: erro, e nada é gravado.
8. Gastos grava a linha no Cloud SQL e devolve o gasto criado.
9. O Gateway traduz o protobuf de volta para JSON e responde **201**.
10. Os três serviços escreveram no log a mesma operação, com o mesmo
    identificador. No Cloud Logging, um filtro por ele mostra a requisição
    inteira.

---

## 5. Onde está cada coisa

| Caminho | O que tem dentro |
|---|---|
| `proto/expenses.proto` | o contrato: mensagens, `CardService` e `ExpenseService` |
| `gateway/app.py` | o Gateway inteiro: rotas, JWT, validação, retry, clientes gRPC |
| `server/cards_service.py` | o serviço de Cartões |
| `server/expenses_service.py` | o serviço de Gastos, incluindo a chamada a Cartões |
| `server/database.py` | acesso ao banco: pool, esquema, `CardStore`, `ExpenseStore`, `UserStore` |
| `server/common.py` | o que os dois microsserviços compartilham: argumentos, log, `serve()` |
| `language/nlu.py` | interpretação de frases em português ("gastei 67 reais num teclado") |
| `web/src/` | o frontend React |
| `web/src/shared/services/gateway.ts` | todas as chamadas do frontend ao Gateway |
| `build/*.Dockerfile` | uma imagem por serviço |
| `infra/deploy.sh` | provisiona o projeto inteiro no GCP |
| `infra/schema.sql` | tabelas e permissões |
| `infra/verifica.sh` | testa o sistema em produção pelas URLs públicas |
| `docs/relatorio.html` | o relatório técnico que é entregue em PDF |

Os stubs (`*_pb2.py`) não são versionados. Localmente, `generate_stubs.sh`
os cria; nos contêineres, eles nascem num estágio de build que não vai para
a imagem final.

### Os RPCs

`CardService`: `RegisterCard`, `ListCards`, `ValidateCard`.

`ExpenseService`: `RegisterExpense`, `SearchExpenses` (stream),
`SummaryByGroup`, `UpdateExpense`, `DeleteExpense`.

### As telas

| Tela | O que faz | RPCs por trás |
|---|---|---|
| Painel | gráficos e totais | `SummaryByGroup` |
| Gastos | lista, cria, edita e apaga | `SearchExpenses`, `RegisterExpense`, `UpdateExpense`, `DeleteExpense` |
| Cartões | lista e cadastra | `ListCards`, `RegisterCard` |
| Assistente | frase em português vira um lançamento | o RPC que a frase pedir |
| Diagnóstico | dispara casos de erro e mostra o que a API respondeu | vários |

---

## 6. O banco

Três tabelas, num banco só, mas com **um usuário por serviço**:

| Tabela | Dono | Quem acessa |
|---|---|---|
| `cards` | serviço de Cartões | `cards_app` |
| `expenses` | serviço de Gastos | `expenses_app` |
| `users` | Gateway | `gateway_app` |

Cada usuário recebe `SELECT, INSERT, UPDATE, DELETE` só na sua tabela.
Nenhum deles pode criar ou alterar tabela: o esquema é aplicado por fora,
pelo `infra/schema.sql`, com o usuário administrativo. Dá para conferir ao
vivo:

```sql
SELECT grantee, table_name, privilege_type
  FROM information_schema.role_table_grants
 WHERE grantee IN ('cards_app','expenses_app','gateway_app');
```

**Não há chave estrangeira entre `expenses` e `cards`.** É proposital: uma
FK acoplaria os dois serviços por baixo do contrato gRPC e impediria separar
os dados em bancos diferentes mais adiante. Quem garante que o cartão existe
é a chamada `ValidateCard`.

A coluna `request_id` em `expenses` tem **índice único**. É a chave de
idempotência, e é ela que faz o retry ser seguro.

---

## 7. Autenticação e segurança

- **Login.** `POST /auth/token` com usuário e senha devolve um JWT. Toda
  rota, exceto `/auth/*` e `/health`, exige esse token.
- **Cadastro.** `POST /auth/register` cria uma conta. Nome repetido: **409**.
- **Senhas.** Guardadas como hash **Argon2id**. A senha em texto nunca é
  gravada. Um usuário que não existe gasta o mesmo tempo de verificação que
  um que existe, para não revelar quais contas existem.
- **Primeira conta.** Se a tabela `users` estiver vazia, o Gateway cria uma
  conta com `BOOTSTRAP_USER` e `BOOTSTRAP_PASSWORD`. A senha vem do Secret
  Manager, e depois da primeira subida ela não é mais usada para nada.
- **Segredos.** `PGPASSWORD`, `JWT_SECRET` e `BOOTSTRAP_PASSWORD` nascem no
  deploy, vão para o Secret Manager e chegam ao contêiner como variável de
  ambiente montada a partir do segredo. Não estão no repositório.
- **Entre serviços.** O Gateway anexa um token de identidade do Google a
  cada chamada gRPC. Sem `roles/run.invoker`, o Cloud Run recusa com 403.
- **Nos contêineres.** Todos rodam como usuário sem privilégio, não como
  root.

---

## 8. Resiliência

**Retry com backoff.** O Gateway repete uma chamada gRPC que falhou por
transporte — `UNAVAILABLE`, `DEADLINE_EXCEEDED` ou `RESOURCE_EXHAUSTED` —
até três vezes, esperando 0,2s e depois 0,4s. Serviços no Cloud Run escalam
a partir do zero: a primeira chamada depois de um período ocioso pode
encontrar a instância ainda subindo.

**Idempotência.** Repetir uma operação que já pode ter sido executada
duplicaria o efeito. `RegisterExpense` leva a chave `request_id`, com índice
único no banco: reenviar devolve o gasto já gravado em vez de criar outro. É
isso que torna o retry seguro — e é a resposta que faltou no trabalho 2.

**Degradação parcial.** Com o serviço de Cartões fora do ar:

| Operação | Resposta |
|---|---|
| Registrar gasto | 503 — precisa conferir o cartão |
| Alterar gasto | 503 — idem |
| Consultar gastos | 200 |
| Totais do painel | 200 |

Gastos prefere recusar a gravar sem conferir. O sistema recusa o que não
consegue garantir e continua servindo o resto.

**Rastreio.** Cada requisição recebe um identificador, enviado na metadata
de toda chamada gRPC e devolvido no cabeçalho `X-Request-Id`. Os três
serviços registram a mesma operação com ele.

**Banco.** O pool verifica a conexão antes de entregá-la, porque o Cloud Run
congela a CPU do contêiner entre requisições e a conexão pode ter morrido
nesse intervalo.

**Prazo.** Toda chamada gRPC tem um limite de tempo. Sem ele, um serviço
lento prenderia o Gateway indefinidamente.

---

## 9. Containerização

Cada serviço tem o seu `Dockerfile`, em `build/`, e todos são **multi-stage**:
o arquivo descreve dois sistemas de arquivos, e só o segundo vira a imagem
final.

No caso dos microsserviços, o primeiro estágio instala o `grpcio-tools` — o
compilador de Protocol Buffers, que passa de 100 MB — e gera os stubs. O
segundo estágio copia só os arquivos gerados. O compilador não entra na
imagem porque, depois que o código foi gerado, ele não serve para mais nada.

| Imagem | Tamanho | Base |
|---|---|---|
| `cards`, `expenses` | 238 MB | `python:3.12-slim` |
| `gateway` | 373 MB | `python:3.12-slim` |
| `web` | 76 MB | `nginxinc/nginx-unprivileged:1.27-alpine` |

Antes era uma imagem só, de 360 MB, com backend e frontend dentro.

---

## 10. Como subir

**Na nuvem**, num projeto com faturamento ativo:

```bash
gcloud auth login
PROJECT=o-projeto bash infra/deploy.sh
```

O script cria Artifact Registry, Cloud SQL, os segredos, as contas de
serviço, as quatro imagens e os quatro serviços, aplica o esquema e verifica
o resultado. É idempotente: rodar de novo reaproveita o que já existe.

```bash
bash infra/verifica.sh     # confere as URLs públicas
bash infra/apaga-vms.sh    # remove as VMs do trabalho anterior
bash infra/relatorio.sh    # preenche as URLs no relatório e nos slides
```

**Localmente**, com Docker:

```bash
docker compose up --build
# http://localhost:8080 — usuário demo, senha demo-password
```

É um contêiner por serviço do Cloud Run, com as mesmas imagens, contra um
PostgreSQL de verdade. Para ver a tolerância a falhas sem mexer na nuvem:

```bash
docker compose stop cards      # registrar gasto passa a dar 503
docker compose start cards     # volta a 201
```

**Os testes:**

```bash
python language/period.py
python server/test_services.py
python gateway/test_gateway.py
cd web && npx tsc --noEmit
```

Os testes de serviço sobem os microsserviços em portas efêmeras e conversam
por canais gRPC reais, incluindo o caso do serviço de Cartões fora do ar e o
reenvio com a mesma chave de idempotência.

---

## 11. Os cinco pontos do retorno do trabalho 2

| O que o professor apontou | O que mudou |
|---|---|
| Senha em texto claro no `.env` | As senhas nascem no deploy e vivem no Secret Manager |
| Login de um usuário só, vindo do ambiente | Tabela `users`, hash Argon2id, cadastro pela tela de login |
| Os dois serviços no mesmo banco e com o mesmo usuário | Três usuários, com permissão só na própria tabela |
| Uma conexão por serviço, protegida por trava | `psycopg_pool`, com verificação antes de entregar a conexão |
| Sem `PGHOST`, caía para SQLite sem avisar | `REQUIRE_POSTGRES` faz o serviço falhar na subida |

---

## 12. Perguntas que podem vir

**"Por que um Gateway, se o navegador podia chamar os serviços direto?"**
Porque aí cada microsserviço precisaria implementar autenticação, validação
e CORS por conta própria, e o navegador precisaria saber onde cada um mora.
Com o Gateway, isso fica num lugar só e os microsserviços podem mudar de
endereço sem o frontend saber.

**"Por que gRPC e não REST entre os serviços?"**
Contrato declarado e verificado na geração do código, mensagem binária menor
e streaming nativo — `SearchExpenses` devolve os gastos em fluxo. Na borda,
onde quem fala é o navegador, continua sendo JSON.

**"Isso é mesmo um sistema distribuído? Está tudo no mesmo projeto."**
Está em quatro processos, em máquinas diferentes, conversando por rede, com
falha parcial possível e tratada. É exatamente por isso que existe retry,
prazo, idempotência e identificador de requisição.

**"E se dois usuários lançarem o mesmo gasto ao mesmo tempo?"**
São requisições diferentes, com identificadores diferentes: viram dois
gastos, que é o certo. A idempotência protege contra a *mesma* requisição
chegar duas vezes, não contra duas requisições parecidas.

**"Por que o SQLite ainda está no código?"**
Para teste e desenvolvimento, onde não faz sentido subir um PostgreSQL. Nas
imagens, `REQUIRE_POSTGRES` está ligada: se `PGHOST` não estiver definida, o
serviço falha ao subir em vez de usar SQLite sem ninguém perceber. Era um
dos pontos do retorno do trabalho 2.

**"Quanto custa manter isso no ar?"**
O Cloud Run cobra por requisição e por tempo de CPU, e desce a zero quando
ninguém usa. O custo que não some é o do Cloud SQL, que está na menor
instância disponível.
