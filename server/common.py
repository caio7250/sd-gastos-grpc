"""O que os dois microsserviços gRPC têm em comum: rótulos, log e o arranque."""

import argparse
import logging
import os
from concurrent import futures

import grpc

import database
import expenses_pb2
REQUEST_ID_KEY = "x-request-id"

METHOD_LABEL = {
    expenses_pb2.METHOD_UNSPECIFIED: "any",
    expenses_pb2.CREDIT: "credit",
    expenses_pb2.DEBIT: "debit",
}

log = logging.getLogger("service")


def request_id(context):
    """O identificador que veio do Gateway, ou "-" se a chamada não trouxe um."""
    for key, value in context.invocation_metadata():
        if key == REQUEST_ID_KEY:
            return value
    return "-"


def forward_metadata(context):
    """A metadata a repassar numa chamada a outro microsserviço."""
    return ((REQUEST_ID_KEY, request_id(context)),)


def log_rpc(context, method, detail):
    """O log que prova a comunicação durante a apresentação."""
    log.info("[%s] %-16s from %-24s %s",
             request_id(context), method, context.peer(), detail)


def serve(name, create_server, default_port, default_database):
    """Lê os argumentos, escolhe o banco e mantém o servidor no ar."""
    parser = argparse.ArgumentParser(description="%s - gRPC microservice" % name)
    # No Cloud Run a porta chega em PORT e o contêiner precisa escutar em
    # todas as interfaces; fora dele, o padrão continua sendo só o loopback.
    parser.add_argument("--host", default=os.environ.get("GRPC_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("PORT", default_port)))
    parser.add_argument("--database", default=default_database,
                        help="SQLite file, used only when PGHOST is not set")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s",
                        datefmt="%H:%M:%S")

    # PGHOST define o banco de produção. O SQLite do --database é um recurso
    # de desenvolvimento e de teste; em produção a ausência de PGHOST é um
    # erro de configuração, e falhar alto é melhor que gravar num arquivo
    # local que some quando o contêiner reinicia.
    if database.postgres_configured():
        sqlite_path = None
        db_label = "postgres %s/%s" % (os.environ["PGHOST"],
                                       os.environ.get("PGDATABASE", ""))
    elif os.environ.get("REQUIRE_POSTGRES", "").lower() in ("1", "true", "yes"):
        raise SystemExit("PGHOST não está definida e REQUIRE_POSTGRES está ligada")
    else:
        sqlite_path = db_label = args.database
        log.warning("sem PGHOST: usando o SQLite %s (desenvolvimento)", sqlite_path)

    server, port = create_server(sqlite_path, "%s:%d" % (args.host, args.port))
    server.start()
    log.info("%s listening on %s:%d (database: %s)", name, args.host, port, db_label)
    try:
        server.wait_for_termination()
    except KeyboardInterrupt:
        server.stop(grace=1)


def new_server():
    return grpc.server(futures.ThreadPoolExecutor(max_workers=10))
