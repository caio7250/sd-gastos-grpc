# Roteiro da apresentação — 15 minutos, três pessoas

Este arquivo é nosso, não entra na entrega. Os slides
(`docs/slides/apresentacao.pdf`) não dizem quem fala o quê; a divisão está
aqui.

Passar de 15 minutos zera o quesito. O roteiro abaixo fecha em **13**,
deixando dois de folga para a troca de quem fala e para uma pergunta no
meio. Quem estiver atrasado corta a última fala da sua parte, nunca a
demonstração.

| Parte | Quem | Páginas | Tempo | Assunto |
|---|---|---|---|---|
| 1 | **Caio Oliveira** | 1 a 7 | 0:00 – 4:30 | O sistema, a arquitetura e a prova de que não há VM |
| 2 | **Gabriel Tavares** | 8 a 11 | 4:30 – 9:00 | A demonstração ao vivo e os logs |
| 3 | **Murilo Rodrigues** | 12 a 24 | 9:00 – 13:00 | Resiliência, engenharia e fechamento |

---

## Antes de começar

Com o sistema no ar, deixe aberto e **já logado**:

- [ ] A interface, numa aba (a URL do serviço `web`)
- [ ] O console do GCP em **Cloud Run → lista de serviços**
- [ ] Outra aba em **Compute Engine → Instâncias de VM** (vazia)
- [ ] Outra em **Cloud Logging**, filtrando os quatro serviços
- [ ] Outra em **SQL → a instância → Cloud SQL Studio**, já conectado
- [ ] Um terminal com `gcloud` autenticado no projeto
- [ ] `bash infra/verifica.sh` rodado, tudo verde
- [ ] Alguns gastos já cadastrados, para o painel não abrir vazio
- [ ] O comando que remove a permissão (parte 3) **copiado**, pronto para colar

Quem apresenta é quem mexe no computador na sua parte. Combine antes quem
fica no teclado para não haver troca de cadeira no meio.

---

# Parte 1 — Caio Oliveira · 0:00 a 4:30

## Página 1 · Capa — 20s

> "Boa noite. Somos Caio, Gabriel e Murilo. Nosso sistema é um controle de
> gastos pessoais, e ele roda inteiro em serviços gerenciados do Google
> Cloud — nenhuma máquina virtual."

## Página 4 · Do que o sistema trata — 50s

> "Um gasto pertence a um cartão. E cartão, aqui, é a dupla nome e método:
> Nubank crédito e Nubank débito são dois registros diferentes, porque o
> limite e a fatura são diferentes.
>
> São dois microsserviços porque são duas responsabilidades que mudam por
> motivos diferentes. Quais cartões existem muda quando você abre uma conta
> nova. O que foi gasto muda o tempo todo."

## Página 5 · De onde viemos — 50s

> "No trabalho anterior isso era cinco máquinas virtuais. Cada uma com um
> script de inicialização, certificado na mão, firewall na mão, e para ver
> log a gente entrava por SSH e rodava `journalctl`.
>
> Agora são quatro serviços no Cloud Run. O HTTPS, o certificado e a escala
> são do Google. O log vai para o Cloud Logging sozinho."

## Página 6 · Arquitetura — 70s

Aponte no diagrama enquanto fala.

> "O navegador fala só com o `web`, que serve a interface e encaminha
> `/api` para o Gateway. O Gateway é a única porta de entrada do backend:
> ele valida, autentica e traduz JSON para Protocol Buffers.
>
> Daí para frente é gRPC. O Gateway chama Cartões e Gastos. E Gastos chama
> Cartões, porque antes de gravar um gasto ele confere se aquele cartão
> existe. Os três gravam no mesmo Cloud SQL, cada um com o seu usuário e só
> na sua tabela."

## Página 7 · O que é gerenciado — 50s

> "Cloud Run roda os contêineres e cuida de TLS e escala. Cloud SQL é o
> PostgreSQL, com backup e atualização do Google. Secret Manager guarda as
> senhas. Artifact Registry guarda as imagens.
>
> O que sobrou para a gente foi a aplicação. É isso que 'gerenciado'
> significa na prática."

## Ainda na página 7, vá para o console — 60s

**Aba do Compute Engine.**

> "Esta é a lista de instâncias de VM do projeto. Está vazia. As cinco VMs
> do trabalho anterior foram excluídas."

**Aba do Cloud Run.**

> "E estes são os quatro serviços, cada um com a sua URL HTTPS emitida pelo
> Google."

*Volte para os slides e passe para o Gabriel.*

---

# Parte 2 — Gabriel Tavares · 4:30 a 9:00

## Página 9 · O fluxo demonstrado — 30s

> "O que vem agora é uma conta criada na hora, um gasto lançado pela
> interface, esse mesmo gasto lido no banco, e a requisição seguida nos
> logs dos três serviços. Tudo pela URL pública: nada de `localhost`, nada
> de SSH."

## Página 10 · Como um clique vira uma linha — 40s

> "O que acontece entre clicar e gravar: o navegador faz um POST, o Gateway
> valida e traduz para Protocol Buffers — que é um formato binário, com o
> contrato declarado num arquivo `.proto` —, Gastos confere o cartão com
> Cartões, e só então grava."

## Depois da página 10, vá para a interface — 150s

Aponte a URL primeiro: é `https://…run.app`, certificado do Google.

1. **Criar conta** ao vivo, com um nome qualquer, e entrar.

   > "Repare que criei uma conta agora. Não é um usuário fixo no ambiente:
   > tem tabela de usuários, e a senha é guardada como hash."

2. **Painel** — aponte os gráficos.

   > "Cada gráfico aqui é uma chamada de resumo ao serviço de Gastos. O
   > Gateway recebeu o GET, traduziu, e devolveu JSON para a tela."

3. **Gastos → Novo gasto** — preencha e salve.

4. **Cloud SQL Studio** — rode:

   ```sql
   SELECT id, product, amount, card, date
     FROM expenses ORDER BY id DESC LIMIT 5;
   ```

   > "Está no banco. Persistência real, num Cloud SQL gerenciado."

## Página 11 · Seguindo uma requisição, e o Cloud Logging — 70s

Volte ao slide, fale, e então vá para o **Cloud Logging** e procure o
identificador da requisição que acabou de acontecer.

> "O Gateway dá um identificador a cada requisição e manda ele junto em toda
> chamada gRPC. Gastos repassa para Cartões. Os três serviços registram a
> mesma operação com o mesmo identificador.
>
> São estas três linhas. É assim que se segue uma requisição num sistema
> distribuído: o log de um serviço sozinho não conta a história."

*Passa para o Murilo.*

---

# Parte 3 — Murilo Rodrigues · 9:00 a 13:00

Esta é a parte que vale mais nota. Se o tempo apertar, corte a página 20,
nunca a demonstração da página 16.

## Página 13 · Repetir a chamada que falhou — 40s

> "O Gateway repete uma chamada gRPC que falhou por transporte: serviço
> indisponível, prazo estourado ou recusa por carga. Três tentativas,
> esperando 0,2 e depois 0,4 segundo.
>
> Isso não é teoria: no Cloud Run os serviços escalam a partir do zero, então
> a primeira chamada depois de um tempo parado pode pegar a instância ainda
> subindo."

## Página 14 · Repetir só onde é seguro — 50s

> "Só que repetir cegamente é perigoso. Se a primeira tentativa já tinha
> gravado e só a resposta se perdeu, a segunda criaria um gasto duplicado.
>
> Por isso o registro de gasto leva uma chave de idempotência. O Gateway
> manda a mesma chave nas três tentativas, e essa chave tem índice único no
> banco. Reenviar devolve o gasto que já existe em vez de criar outro.
>
> No trabalho 2 nós respondemos que não dava para repetir essa chamada. Essa
> é a resposta que faltava."

## Página 15 · Com Cartões fora do ar — 20s

> "O que acontece quando o serviço de Cartões some: o que depende dele
> recusa, o que não depende continua servindo. Isso é degradação parcial."

## Página 16 → terminal · A demonstração — 100s

Fale o slide e vá para o **terminal**. Cole o comando (troque o projeto):

```bash
gcloud run services remove-iam-policy-binding cards --region=us-central1 \
  --member="serviceAccount:sd-expenses@PROJETO.iam.gserviceaccount.com" \
  --role=roles/run.invoker
```

> "Acabei de tirar do serviço de Gastos a permissão de chamar Cartões. Para
> o sistema, Cartões deixou de existir."

**Na interface, tente registrar um gasto.**

> "503. E repare no que *não* aconteceu: o sistema não caiu, e não gravou um
> gasto sem conferir o cartão. Gastos prefere recusar."

**Ainda na interface, consulte os gastos e abra o painel.**

> "Continuam funcionando. A falha ficou contida no que realmente depende do
> serviço que sumiu."

**No Cloud Logging**, mostre as três tentativas com espera crescente.

**Devolva a permissão** (mesmo comando com `add-iam-policy-binding`) e
registre o gasto de novo.

> "201. E no banco não tem duplicata — é a chave de idempotência fazendo o
> trabalho dela."

## Página 18 · Uma imagem por serviço — 40s

> "Cada serviço tem o seu Dockerfile, em dois estágios. O compilador do
> Protocol Buffers pesa mais de 100 MB e só serve para gerar código: ele
> vive no estágio de build e não entra na imagem final.
>
> Saímos de uma imagem única de 360 MB para 238 por microsserviço e 76 no
> frontend. E todas rodam como usuário sem privilégio, não como root."

## Página 19 · Segurança — 30s

> "As senhas são geradas no deploy e guardadas no Secret Manager — não estão
> no código nem em `.env`. Cada serviço tem o seu usuário de banco, com
> permissão só na sua tabela. E as senhas de login são Argon2id: a senha em
> texto nunca chega ao banco."

## Página 20 · O retorno do trabalho 2 — 30s

> "Os cinco pontos que o professor apontou no trabalho 2 estão todos nesta
> tabela, com o que fizemos em cada um."

## Páginas 21, 22 e 24 · Fechamento — 30s

> "As URLs dos quatro serviços estão aqui e no relatório.
>
> Fechando: quatro serviços no Cloud Run com HTTPS gerenciado, Cloud SQL
> para persistência, segredos no Secret Manager, um usuário de banco por
> serviço, e retry com idempotência para tolerar a queda de um
> microsserviço. Nenhuma VM. Obrigado."

---

## Perguntas prováveis, e quem responde

Quem recebe a pergunta responde. Se travar, passa para quem está na lista.

**"Por que os microsserviços têm URL pública?"** — *Caio*
Têm URL gerenciada, mas não são públicos: exigem token de identidade. Sem
`roles/run.invoker`, o Cloud Run responde 403 antes de chegar ao contêiner.
Só o Gateway e, para Cartões, o serviço de Gastos têm essa permissão.

**"Como o gRPC funciona no Cloud Run?"** — *Caio*
O serviço é implantado com `--use-http2`, que faz o Cloud Run falar h2c com
o contêiner. O TLS termina na borda do Google; o servidor gRPC escuta em
texto claro na porta que vem na variável `PORT`.

**"O que é Protocol Buffers, e por que não JSON entre os serviços?"** — *Gabriel*
É um formato binário com contrato declarado em `proto/expenses.proto`. O
contrato é verificado em tempo de compilação dos stubs, e a mensagem é bem
menor que o JSON equivalente. O JSON fica na borda, onde o navegador está.

**"Onde está a comunicação entre microsserviços?"** — *Gabriel*
`server/expenses_service.py`, método `_validate_card`. Gastos abre um canal
gRPC para Cartões antes de gravar e antes de alterar. Na nuvem isso
atravessa a rede entre dois serviços do Cloud Run, com token de identidade.

**"Por que retry só em algumas chamadas?"** — *Murilo*
Porque repetir uma operação que já pode ter sido executada duplica o efeito.
Só repetimos o que é idempotente — e o registro de gasto virou idempotente
quando ganhou a chave `request_id`.

**"E se o banco cair?"** — *Murilo*
O pool detecta a conexão morta e abre outra. Se a instância estiver fora, as
chamadas falham com 503 e voltam sozinhas quando ela retorna: não há estado
em memória para reconstruir.

**"Por que não há chave estrangeira entre gastos e cartões?"** — *Murilo*
Ela acoplaria os dois serviços por baixo do contrato gRPC e impediria
separá-los em bancos distintos depois. Quem garante o cartão é a chamada
`ValidateCard`.

**"Como vocês aplicam o esquema do banco?"** — *Caio*
`infra/schema.sql`, aplicado pela API de importação do Cloud SQL. Os usuários
dos serviços não têm permissão de criar tabela — só ler e escrever na sua.

**"Quanto isso custa?"** — *Caio*
Cloud Run cobra por requisição e por tempo de CPU, e os serviços escalam a
zero quando ninguém usa. O custo fixo é o Cloud SQL, que é a menor instância
disponível.
