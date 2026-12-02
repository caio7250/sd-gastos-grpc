"""API Gateway: recebe HTTP/JSON, autentica, valida e traduz para gRPC."""

import contextvars
import datetime
import functools
import logging
import os
import secrets
import sys
import time
import uuid
from typing import Annotated, Literal, Optional, get_args

import grpc
import jwt
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StringConstraints

import expenses_pb2
import expenses_pb2_grpc
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError

# O store de usuários mora em server/, junto das outras tabelas.
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))
import database   # noqa: E402

# O pacote language/ fica na raiz do repositório.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from language import nlu, period   # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("gateway")

# Em produção o JWT_SECRET chega como variável de ambiente preenchida pelo
# Secret Manager; sorteá-lo só serve para desenvolvimento, onde os tokens
# param de valer a cada reinício.
JWT_SECRET = os.environ.get("JWT_SECRET") or secrets.token_urlsafe(32)
if "JWT_SECRET" not in os.environ:
    log.warning("JWT_SECRET not set; using a random one for this run")
JWT_TTL_SECONDS = int(os.environ.get("JWT_TTL_SECONDS", "3600"))

# Argon2id com os parâmetros padrão da biblioteca, que seguem a recomendação
# da OWASP. O hash carrega o sal e o custo, então verificar não precisa de
# nada guardado à parte.
_hasher = PasswordHasher()

# Hash fixo, usado só para gastar o mesmo tempo quando o usuário não existe.
_ABSENT_USER_HASH = _hasher.hash(secrets.token_urlsafe(32))

_users = None


def users():
    """O store de usuários, aberto na primeira vez que alguém faz login."""
    global _users
    if _users is None:
        _users = database.UserStore(
            None if database.postgres_configured()
            else os.environ.get("USERS_SQLITE", "data/users.db"))
        _seed_first_user()
    return _users


def _seed_first_user():
    """Cria o primeiro usuário a partir do ambiente, se a tabela estiver vazia.

    É o que permite entrar num ambiente recém-criado sem um cadastro manual.
    A senha vem do Secret Manager e é gravada como hash; o valor em texto
    nunca chega ao banco.
    """
    name = os.environ.get("BOOTSTRAP_USER", "")
    password = os.environ.get("BOOTSTRAP_PASSWORD", "")
    if not (name and password) or _users.count():
        return
    if _users.create(name, _hasher.hash(password)):
        log.info("usuário inicial %r criado", name)

Method = Literal["CREDIT", "DEBIT"]
# Lista fechada: uma chamada direta à API não passa pelo prompt da LLM.
Category = Literal["food", "transport", "technology", "leisure", "health",
                   "housing", "education", "clothing", "other"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                        max_length=120)]
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


class Credentials(BaseModel):
    username: str
    password: str


class CardIn(BaseModel):
    name: Text
    method: Method


class ExpenseIn(BaseModel):
    product: Text
    description: Annotated[str, StringConstraints(max_length=500)] = ""
    amount: float = Field(gt=0, le=1_000_000_000)
    card: Text
    method: Method
    category: Category = "other"
    date: Optional[Annotated[str, StringConstraints(pattern=DATE_PATTERN)]] = None


class CommandIn(BaseModel):
    """O texto que o usuário digitou na interface web, em português."""
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                           max_length=500)]


app = FastAPI(title="Expense tracking gateway",
              description="HTTP/JSON in front of the gRPC microservices.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",")],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


REQUEST_ID_KEY = "x-request-id"
_request_id = contextvars.ContextVar("request_id", default="-")


def _clean_id(value):
    """Aceita um id vindo de fora, mas só se for curto e alfanumérico."""
    if not value:
        return None
    safe = "".join(c for c in value if c.isalnum() or c in "-_")[:32]
    return safe or None


@app.middleware("http")
async def tag_request(request: Request, call_next):
    """Dá um identificador curto a cada requisição e o devolve na resposta."""
    rid = _clean_id(request.headers.get(REQUEST_ID_KEY)) or secrets.token_hex(4)
    token = _request_id.set(rid)
    try:
        response = await call_next(request)
    finally:
        _request_id.reset(token)
    response.headers[REQUEST_ID_KEY] = rid
    return response


@app.exception_handler(RequestValidationError)
async def bad_request(request, exc):
    """O FastAPI responde 422 por padrão; o enunciado pede 400."""
    problems = []
    for error in exc.errors():
        field = ".".join(str(p) for p in error["loc"] if p not in ("body", "query"))
        problems.append("%s: %s" % (field, error["msg"]) if field else error["msg"])
    return JSONResponse(status_code=400, content={"detail": "; ".join(problems)})


_bearer = HTTPBearer(auto_error=False)


def require_token(credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer)):
    if credentials is None:
        raise HTTPException(401, "missing bearer token",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"})
    return claims["sub"]


@app.post("/auth/register", status_code=201)
def register(body: Credentials):
    """Cria uma conta. A senha é gravada como hash Argon2id, nunca em texto."""
    if not users().create(body.username.strip(), _hasher.hash(body.password)):
        raise HTTPException(409, "username already taken")
    log.info("[%s] conta criada: %s", _request_id.get(), body.username.strip())
    return {"username": body.username.strip()}


@app.post("/auth/token")
def login(body: Credentials):
    """Troca usuário e senha por um JWT."""
    account = users().find(body.username.strip())
    try:
        if account is None:
            # Verifica contra um hash descartável mesmo sem o usuário existir:
            # sem isso, o tempo de resposta diria quais nomes estão cadastrados.
            _hasher.verify(_ABSENT_USER_HASH, body.password)
        else:
            _hasher.verify(account["password_hash"], body.password)
    except (VerifyMismatchError, VerificationError):
        raise HTTPException(401, "invalid username or password")
    if account is None:
        raise HTTPException(401, "invalid username or password")

    token = jwt.encode({"sub": account["username"],
                        "exp": int(time.time()) + JWT_TTL_SECONDS},
                       JWT_SECRET, algorithm="HS256")
    return {"access_token": token, "token_type": "bearer",
            "expires_in": JWT_TTL_SECONDS}


@app.get("/health")
def health():
    return {"status": "ok"}


METHOD_TO_PROTO = {"CREDIT": expenses_pb2.CREDIT, "DEBIT": expenses_pb2.DEBIT}
METHOD_FROM_PROTO = {v: k for k, v in METHOD_TO_PROTO.items()}
# O prompt usa "credit"/"debit"; o contrato HTTP usa "CREDIT"/"DEBIT".
METHOD_LABEL = {v: k.lower() for k, v in METHOD_TO_PROTO.items()}
METHOD_FROM_LABEL = {k.lower(): k for k in METHOD_TO_PROTO}

# Como cada falha do gRPC aparece para quem chamou em HTTP.
_HTTP_STATUS = {
    grpc.StatusCode.INVALID_ARGUMENT: 400,
    grpc.StatusCode.NOT_FOUND: 404,
    grpc.StatusCode.UNAVAILABLE: 503,
    grpc.StatusCode.DEADLINE_EXCEEDED: 504,
}


class _CloudRunIdentity(grpc.AuthMetadataPlugin):
    """Anexa um token de identidade a cada chamada a um serviço do Cloud Run.

    Os microsserviços exigem IAM: a URL é pública, mas só quem apresenta um
    token assinado pelo Google para aquela audiência entra. A audiência é a
    própria URL do serviço chamado.

    A biblioteca google-auth guarda o token e o renova sozinha quando falta
    pouco para expirar, então não há cache a escrever aqui.
    """

    def __init__(self, audience):
        super().__init__()
        from google.auth.transport.requests import Request
        from google.oauth2 import id_token as id_token_module
        self._audience = audience
        self._request = Request()
        self._fetch = id_token_module.fetch_id_token

    def __call__(self, context, callback):
        try:
            token = self._fetch(self._request, self._audience)
            callback((("authorization", "Bearer " + token),), None)
        except Exception as error:      # noqa: BLE001
            callback((), error)


def _channel(address):
    """Abre o canal para um microsserviço.

    Uma URL https:// é um serviço do Cloud Run: canal TLS na porta 443, com
    token de identidade. Qualquer outro valor é host:porta em texto claro —
    o que vale no docker compose e nos testes, onde não há TLS nem IAM.
    """
    if not address.startswith("https://"):
        return grpc.insecure_channel(address)

    host = address[len("https://"):].rstrip("/")
    credentials = grpc.composite_channel_credentials(
        grpc.ssl_channel_credentials(),
        grpc.metadata_call_credentials(_CloudRunIdentity(address)),
    )
    return grpc.secure_channel(host + ":443", credentials)


@functools.lru_cache(maxsize=None)
def cards():
    return expenses_pb2_grpc.CardServiceStub(
        _channel(os.environ.get("CARDS_ADDR", "localhost:50052")))


@functools.lru_cache(maxsize=None)
def expenses():
    return expenses_pb2_grpc.ExpenseServiceStub(
        _channel(os.environ.get("EXPENSES_ADDR", "localhost:50051")))


# Falhas de transporte: o serviço não respondeu, ou demorou demais. Repetir
# faz sentido porque a chamada provavelmente nem chegou a ser executada.
_RETRYABLE = (grpc.StatusCode.UNAVAILABLE,
              grpc.StatusCode.DEADLINE_EXCEEDED,
              grpc.StatusCode.RESOURCE_EXHAUSTED)

RPC_TIMEOUT = float(os.environ.get("RPC_TIMEOUT", "10"))
RPC_ATTEMPTS = int(os.environ.get("RPC_ATTEMPTS", "3"))


def call(name, rpc, request, stream=False, idempotent=True):
    """Chama o microsserviço, com retry, e traduz erros gRPC para HTTP.

    O retry é condicional de propósito. Repetir uma chamada que já pode ter
    sido executada do outro lado duplicaria o efeito; só é seguro quando a
    operação é idempotente — e o único registro que não era, RegisterExpense,
    passou a ser ao ganhar a chave `request_id`.

    A espera entre tentativas cresce (0,2s, 0,4s): um serviço que acabou de
    subir no Cloud Run precisa de um instante, e martelá-lo não ajuda.
    """
    rid = _request_id.get()
    log.info("[%s] %-16s JSON -> protobuf %d bytes", rid, name, request.ByteSize())
    tentativas = RPC_ATTEMPTS if idempotent else 1

    for tentativa in range(1, tentativas + 1):
        try:
            result = rpc(request, timeout=RPC_TIMEOUT,
                         metadata=((REQUEST_ID_KEY, rid),))
            return list(result) if stream else result
        except grpc.RpcError as error:
            ultima = tentativa == tentativas
            if error.code() not in _RETRYABLE or ultima:
                if error.code() in _RETRYABLE:
                    log.warning("[%s] %s falhou em %d tentativa(s): %s",
                                rid, name, tentativa, error.code().name)
                raise HTTPException(_HTTP_STATUS.get(error.code(), 502),
                                    error.details() or error.code().name)
            espera = 0.2 * (2 ** (tentativa - 1))
            log.warning("[%s] %s: %s, tentando de novo em %.1fs (%d/%d)",
                        rid, name, error.code().name, espera, tentativa, tentativas)
            time.sleep(espera)


def card_json(card):
    return {"name": card.name,
            "methods": [METHOD_FROM_PROTO[m] for m in card.methods]}


def expense_json(e):
    return {"id": e.id, "product": e.product, "description": e.description,
            "amount": e.amount, "card": e.card,
            "method": METHOD_FROM_PROTO.get(e.method), "category": e.category,
            "date": e.date, "created_at": e.created_at}


def expense_filter(
    card: Optional[str] = None,
    method: Optional[Method] = None,
    category: Optional[Category] = None,
    start_date: Optional[str] = Query(None, pattern=DATE_PATTERN),
    end_date: Optional[str] = Query(None, pattern=DATE_PATTERN),
):
    """Parâmetros de consulta comuns à busca e ao resumo."""
    return expenses_pb2.Filter(
        card=card or "", method=METHOD_TO_PROTO.get(method, 0),
        category=category or "", start_date=start_date or "",
        end_date=end_date or "")


api = APIRouter(dependencies=[Depends(require_token)])


@api.get("/cards")
def list_cards():
    response = call("ListCards", cards().ListCards, expenses_pb2.ListCardsRequest())
    return {"cards": [card_json(c) for c in response.cards]}


@api.post("/cards", status_code=201)
def register_card(body: CardIn):
    response = call("RegisterCard", cards().RegisterCard,
                    expenses_pb2.RegisterCardRequest(
                        name=body.name, method=METHOD_TO_PROTO[body.method]))
    content = {"message": response.message, "created": response.created}
    # Cartão que já existia não é criação: 200 em vez de 201.
    return content if response.created else JSONResponse(content, status_code=200)


@api.get("/cards/validate")
def validate_card(name: str = Query(min_length=1), method: Optional[Method] = None):
    response = call("ValidateCard", cards().ValidateCard,
                    expenses_pb2.ValidateCardRequest(
                        name=name, method=METHOD_TO_PROTO.get(method, 0)))
    return {"exists": response.exists, "name": response.name,
            "message": response.message,
            "suggestions": [card_json(c) for c in response.suggestions]}


@api.post("/expenses", status_code=201)
def register_expense(body: ExpenseIn):
    response = call("RegisterExpense", expenses().RegisterExpense,
                    expenses_pb2.RegisterExpenseRequest(
                        product=body.product, description=body.description,
                        amount=body.amount, card=body.card,
                        method=METHOD_TO_PROTO[body.method],
                        category=body.category, date=body.date or "",
                        request_id=_request_id.get()))
    if not response.ok:
        # O serviço de Gastos recusou: o cartão não existe naquele método.
        raise HTTPException(400, response.message)
    return {"message": response.message, "expense": expense_json(response.expense)}


@api.get("/expenses")
def search_expenses(filters=Depends(expense_filter)):
    found = call("SearchExpenses", expenses().SearchExpenses, filters, stream=True)
    return {"expenses": [expense_json(e) for e in found]}


@api.get("/expenses/summary")
def summary(group_by: Literal["category", "card", "method"] = "category",
            filters=Depends(expense_filter)):
    response = call("SummaryByGroup", expenses().SummaryByGroup,
                    expenses_pb2.SummaryRequest(group_by=group_by, filter=filters))
    return {"totals": [{"key": t.key, "total": t.total, "count": t.count}
                       for t in response.totals],
            "grand_total": response.grand_total}


@api.put("/expenses/{expense_id}")
def update_expense(body: ExpenseIn,
                   expense_id: int = Path(gt=0, description="id do gasto")):
    """Altera um gasto. O corpo é o gasto inteiro, como ele deve ficar."""
    response = call("UpdateExpense", expenses().UpdateExpense,
                    expenses_pb2.UpdateExpenseRequest(
                        id=expense_id, product=body.product,
                        description=body.description, amount=body.amount,
                        card=body.card, method=METHOD_TO_PROTO[body.method],
                        category=body.category, date=body.date or ""))
    if not response.ok:
        raise HTTPException(400, response.message)
    return {"message": response.message, "expense": expense_json(response.expense)}


@api.delete("/expenses/{expense_id}")
def delete_expense(expense_id: int = Path(gt=0, description="id do gasto")):
    response = call("DeleteExpense", expenses().DeleteExpense,
                    expenses_pb2.DeleteExpenseRequest(id=expense_id))
    return {"message": response.message}


@api.get("/meta")
def meta():
    """As listas fechadas que a interface usa para montar os formulários."""
    return {
        "methods": list(METHOD_TO_PROTO),
        "categories": list(get_args(Category)),
        "periods": list(period.PERIOD_LABELS),
        "group_by": ["category", "card", "method"],
        "nlu": {"enabled": bool(os.environ.get("ANTHROPIC_API_KEY")),
                "model": nlu.model_name()},
    }


def _labeled_cards():
    """Cartões reais, como o prompt do modelo os espera: [(nome, ['credit'])]."""
    response = call("ListCards", cards().ListCards, expenses_pb2.ListCardsRequest())
    return [(c.name, [METHOD_LABEL[m] for m in c.methods]) for c in response.cards]


def _interpret(text, cards_list):
    """Texto -> (comando, qual interpretador respondeu, motivo da queda)."""
    today = datetime.date.today().isoformat()
    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            return nlu.interpret(text, cards_list, today), "claude", None
        except Exception as error:      # noqa: BLE001 - qualquer falha cai no offline
            log.warning("[%s] nlu: %s", _request_id.get(), nlu.explain(error))
            return (nlu.interpret_offline(text, cards_list, today), "offline",
                    nlu.explain(error))
    return nlu.interpret_offline(text, cards_list, today), "offline", "no API key"


def _resolve_card(name, method, registered):
    """Confere o cartão no CardService antes de qualquer gravação."""
    if not name:
        return None, None, {"status": "needs_card",
                            "message": "which card was it?",
                            "suggestions": [{"name": n, "methods": m}
                                            for n, m in registered]}

    found = call("ValidateCard", cards().ValidateCard,
                 expenses_pb2.ValidateCardRequest(name=name))
    if not found.exists:
        return None, None, {"status": "needs_card", "message": found.message,
                            "suggestions": [card_json(c) for c in found.suggestions]}

    name = found.name
    available = dict((n, m) for n, m in registered).get(name, [])
    if method:
        pair = call("ValidateCard", cards().ValidateCard,
                    expenses_pb2.ValidateCardRequest(
                        name=name, method=METHOD_TO_PROTO[method]))
        if not pair.exists:
            return None, None, {"status": "needs_method", "message": pair.message,
                                "suggestions": [{"name": name, "methods":
                                                 [METHOD_FROM_LABEL[m] for m in available]}]}
        return name, method, None

    # Método não informado: só há o que decidir se o cartão tem os dois.
    if len(available) == 1:
        return name, METHOD_FROM_LABEL[available[0]], None
    return None, None, {"status": "needs_method",
                        "message": "was %s credit or debit?" % name,
                        "suggestions": [{"name": name, "methods":
                                         [METHOD_FROM_LABEL[m] for m in available]}]}


def _do_register_card(args):
    created = []
    for card in args.get("cards") or []:
        name = str(card.get("name", "")).strip()
        method = str(card.get("method", "")).upper()
        if not name or method not in METHOD_TO_PROTO:
            continue
        response = call("RegisterCard", cards().RegisterCard,
                        expenses_pb2.RegisterCardRequest(
                            name=name, method=METHOD_TO_PROTO[method]))
        created.append({"message": response.message, "created": response.created})
    if not created:
        return {"status": "rejected", "message": "no valid card in the command"}
    return {"status": "ok", "message": "; ".join(c["message"] for c in created),
            "result": {"cards": created}}


def _do_register_expense(args, registered):
    when = args.get("date") or period.transaction_date(
        args.get("date_label") or args.get("period") or "")

    name, method, problem = _resolve_card(
        args.get("card", ""), str(args.get("method", "")).upper() or "", registered)
    if problem:
        # Devolve o que falta e as opções, em vez de descartar o comando.
        problem["pending"] = dict(args, date=when)
        return problem

    amount = float(args.get("amount") or 0)
    if amount <= 0:
        return {"status": "rejected", "message": "amount must be greater than zero"}

    response = call("RegisterExpense", expenses().RegisterExpense,
                    expenses_pb2.RegisterExpenseRequest(
                        product=str(args.get("product") or "expense"),
                        description=str(args.get("description") or ""),
                        amount=amount, card=name,
                        method=METHOD_TO_PROTO[method],
                        category=str(args.get("category") or "other"),
                        date=when, request_id=_request_id.get()))
    if not response.ok:
        return {"status": "rejected", "message": response.message}
    return {"status": "ok", "message": response.message,
            "result": {"expense": expense_json(response.expense)}}


def _nlu_filter(args):
    """Filtro do protobuf a partir dos args do modelo, com o período resolvido."""
    start, end = period.resolve(args.get("period") or "")
    method = str(args.get("method", "")).upper()
    category = str(args.get("category", ""))
    return expenses_pb2.Filter(
        card=str(args.get("card", "")),
        method=METHOD_TO_PROTO.get(method, 0),
        category=category if category in get_args(Category) else "",
        start_date=start, end_date=end)


@api.post("/nlu/interpret")
def interpret_command(body: CommandIn):
    """Interpreta o texto e executa o comando, pelos mesmos RPCs das rotas acima."""
    started = time.monotonic()
    registered = _labeled_cards()
    command, interpreter, fallback = _interpret(body.text, registered)
    action = command.get("action", "unknown")
    args = command.get("args") or {}
    log.info("[%s] %-16s %-18s %r", _request_id.get(), "NLU", action, body.text)

    if action == "register_card":
        outcome = _do_register_card(args)
    elif action == "list_cards":
        outcome = {"status": "ok", "message": "%d cards" % len(registered),
                   "result": {"cards": [{"name": n, "methods":
                                         [METHOD_FROM_LABEL[m] for m in ms]}
                                        for n, ms in registered]}}
    elif action == "register_expense":
        outcome = _do_register_expense(args, registered)
    elif action == "search_expenses":
        filters = _nlu_filter(args)
        found = call("SearchExpenses", expenses().SearchExpenses, filters, stream=True)
        outcome = {"status": "ok", "message": "%d expenses" % len(found),
                   "result": {"expenses": [expense_json(e) for e in found],
                              "filter": _filter_json(filters)}}
    elif action == "summary":
        group_by = args.get("group_by") if args.get("group_by") in (
            "category", "card", "method") else "category"
        filters = _nlu_filter(args)
        response = call("SummaryByGroup", expenses().SummaryByGroup,
                        expenses_pb2.SummaryRequest(group_by=group_by, filter=filters))
        outcome = {"status": "ok", "message": "total %.2f" % response.grand_total,
                   "result": {"group_by": group_by,
                              "totals": [{"key": t.key, "total": t.total,
                                          "count": t.count} for t in response.totals],
                              "grand_total": response.grand_total,
                              "filter": _filter_json(filters)}}
    else:
        outcome = {"status": "unknown",
                   "message": args.get("reason") or "command not understood"}

    return dict(outcome, action=action, args=args, interpreter=interpreter,
                model=nlu.model_name() if interpreter == "claude" else None,
                fallback_reason=fallback,
                elapsed_ms=int((time.monotonic() - started) * 1000))


def _filter_json(filters):
    """O filtro que de fato foi para o protobuf — a interface exibe ao usuário."""
    return {"card": filters.card or None,
            "method": METHOD_FROM_PROTO.get(filters.method),
            "category": filters.category or None,
            "start_date": filters.start_date or None,
            "end_date": filters.end_date or None}


app.include_router(api)
