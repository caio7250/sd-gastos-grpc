# Roteiro da apresentação — 15 minutos

Passar de 15 minutos zera o quesito. O roteiro abaixo fecha em **12**,
deixando três de folga. O enunciado pede três coisas demonstradas ao vivo:
o fluxo completo por HTTPS, a ausência de VMs e a tolerância a falhas.

**Antes de começar**, com o sistema no ar:

- [ ] A interface aberta e logada numa aba (a URL do serviço `web`)
- [ ] O console do GCP noutra, em **Cloud Run → lista de serviços**
- [ ] Uma terceira em **Compute Engine → Instâncias de VM** (deve estar vazia)
- [ ] Uma quarta em **Cloud Logging**, filtrando pelos quatro serviços
- [ ] Um terminal com `gcloud` autenticado no projeto
- [ ] `bash infra/verifica.sh` rodado, com tudo verde
- [ ] Alguns gastos já cadastrados, para o painel não abrir vazio

---

## 0:00 — 2:00 · O domínio e a migração

> "Controle de gastos pessoais. Um gasto pertence a um cartão, e cartão é a
> dupla nome e método — Nubank crédito e Nubank débito são registros
> diferentes. São dois microsserviços porque são duas responsabilidades que
> mudam por motivos diferentes: quais cartões existem, e o que foi gasto."

Mostre a aba do **Compute Engine**, vazia:

> "No trabalho anterior isto rodava em cinco VMs. Não há mais nenhuma. Tudo
> que vocês vão ver está em Cloud Run e Cloud SQL."

Depois a aba do **Cloud Run**, com os quatro serviços.

## 2:00 — 5:00 · O fluxo completo, por HTTPS

Na interface, aponte a URL: é `https://…run.app`, certificado gerenciado.

**Crie uma conta ao vivo** — mostra que a autenticação é multiusuário de
verdade, e não um login fixo. Entre com ela.

**Painel** → aponte os gráficos.

> "Cada gráfico é um `SummaryByGroup`, um RPC do microsserviço de Gastos. O
> Gateway recebeu o GET, traduziu para Protocol Buffers e devolveu JSON."

**Gastos → Novo gasto** → preencha e salve.

Vá ao **Cloud SQL Studio** (SQL → a instância → Cloud SQL Studio) e rode:

```sql
SELECT id, product, amount, card, date FROM expenses ORDER BY id DESC LIMIT 5;
```

> "Está no banco. Persistência real, num Cloud SQL gerenciado."

## 5:00 — 7:00 · Os logs no Cloud Logging

No **Cloud Logging**, procure o id da requisição que acabou de acontecer:

> "O Gateway dá um identificador a cada requisição e o envia junto em toda
> chamada gRPC. O serviço de Gastos repassa ao de Cartões. Os três serviços
> registram a mesma operação com o mesmo id — é assim que se segue uma
> requisição num sistema distribuído."

Mostre as três linhas com o mesmo `[id]`.

## 7:00 — 10:00 · Tolerância a falhas

Este é o ponto que vale mais. Pelo terminal, tire a permissão do Gateway de
invocar o serviço de Cartões:

```bash
gcloud run services remove-iam-policy-binding cards --region=us-central1 \
  --member="serviceAccount:sd-expenses@PROJETO.iam.gserviceaccount.com" \
  --role=roles/run.invoker
```

Na interface, tente **registrar um gasto**:

> "Falhou com 503. Repare no que não aconteceu: o sistema não caiu, e não
> gravou um gasto sem conferir o cartão. O serviço de Gastos prefere recusar."

Agora **consulte os gastos** e abra o **Painel**:

> "Continuam funcionando. A falha ficou contida no que de fato depende do
> serviço ausente — isso é degradação parcial, não indisponibilidade."

Mostre no **Cloud Logging** as três tentativas com espera crescente.

Devolva a permissão e registre o gasto de novo: **201**.

> "E o banco não tem duplicata. O registro leva uma chave de idempotência com
> índice único: as três tentativas usam a mesma chave, então, mesmo que a
> primeira tivesse gravado e a resposta se perdido, a segunda devolveria o
> mesmo registro em vez de criar outro. É isso que torna o retry seguro."

## 10:00 — 11:30 · Código e Dockerfiles

Abra `build/cards.Dockerfile`:

> "Multi-stage. O compilador do Protocol Buffers pesa mais de 100 MB e vive só
> no estágio de build; a imagem final recebe só os arquivos gerados. Saímos de
> uma imagem única de 360 MB para 238 MB por microsserviço. E rodam como
> usuário sem privilégio, não como root."

Abra o console de **Secret Manager**:

> "Nenhuma senha está no código nem no repositório. São geradas no deploy e o
> Cloud Run as monta como variável de ambiente."

## 11:30 — 12:00 · Fechamento

> "Resumindo: quatro serviços no Cloud Run com HTTPS gerenciado, Cloud SQL
> para persistência, segredos no Secret Manager, um usuário de banco por
> serviço com permissão só na sua tabela, e retry com idempotência para
> tolerar falha de um microsserviço. Nenhuma VM. Obrigado."

---

## Perguntas prováveis

**"Por que os microsserviços têm URL pública?"**
Têm URL gerenciada, mas não são públicos: exigem token de identidade. Sem
`roles/run.invoker`, o Cloud Run responde 403 antes de chegar ao contêiner.
Só o Gateway e, para Cartões, o serviço de Gastos têm essa permissão.

**"Como o gRPC funciona no Cloud Run?"**
O serviço é implantado com `--use-http2`, que faz o Cloud Run falar h2c com o
contêiner. O TLS termina na borda do Google; o servidor gRPC escuta em texto
claro na porta que vem em `PORT`.

**"Por que retry só em algumas chamadas?"**
Porque repetir uma operação que já pode ter sido executada duplica o efeito.
Só repetimos o que é idempotente — e o registro de gasto virou idempotente ao
ganhar a chave `request_id`.

**"E se o banco cair?"**
O pool detecta a conexão morta e abre outra. Se a instância estiver fora, as
chamadas falham com 503 e voltam a funcionar sozinhas quando ela retorna —
não há estado em memória para reconstruir.

**"Onde está a comunicação entre microsserviços?"**
`server/expenses_service.py`, método `_validate_card`: o serviço de Gastos
abre um canal gRPC para o de Cartões antes de gravar e de alterar. Na nuvem
isso atravessa a rede entre dois serviços do Cloud Run, com token de
identidade.

**"Por que não há chave estrangeira entre as tabelas?"**
Ela acoplaria os dois serviços por baixo do contrato gRPC, e impediria separá-los
em bancos distintos. Quem garante o cartão é a chamada `ValidateCard`.

**"Como vocês aplicam o esquema?"**
`infra/schema.sql`, aplicado pela API de importação do Cloud SQL. Os usuários
dos serviços não têm permissão de criar tabela — só DML na sua própria.
