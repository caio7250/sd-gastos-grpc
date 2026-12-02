"""Acesso a dados: um store por microsserviço, sobre um pool de conexões."""

import datetime
import difflib
import os
import sqlite3
import threading

VALID_GROUPS = ("category", "card", "method")

# O Cloud SQL aceita um número limitado de conexões simultâneas, e cada
# instância do Cloud Run abre o seu próprio pool. Mantê-lo pequeno deixa
# espaço para o serviço escalar horizontalmente sem esgotar o banco.
POOL_MIN = int(os.environ.get("DB_POOL_MIN", "1"))
POOL_MAX = int(os.environ.get("DB_POOL_MAX", "5"))


def postgres_configured():
    """True quando o ambiente aponta para um PostgreSQL."""
    return bool(os.environ.get("PGHOST"))


class _Store:
    """Base dos stores. Em produção, um pool; nos testes, um arquivo SQLite.

    O pool existe porque uma conexão única protegida por lock serializa todas
    as consultas: duas requisições simultâneas esperam uma pela outra mesmo
    tendo CPU e banco livres. Com o pool, cada uma pega a sua conexão.

    A API é deliberadamente `_rows`/`_count` em vez de devolver um cursor: a
    conexão precisa voltar ao pool antes de a função retornar, então os
    resultados são lidos aqui dentro.
    """

    SCHEMA = ()        # instruções CREATE; {id_column} muda conforme o banco
    MIGRATIONS = ()    # ALTERs idempotentes, aplicados depois do SCHEMA

    def __init__(self, sqlite_path=None):
        self._postgres = sqlite_path is None
        if self._postgres:
            self._open_pool()
        else:
            self._open_sqlite(sqlite_path)
        self._create_schema()

    # ---- abertura --------------------------------------------------------

    def _open_pool(self):
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        # conninfo vazio: host, usuário, senha e banco vêm das variáveis PG*
        # do ambiente, que no Cloud Run são preenchidas pelo Secret Manager.
        self._pool = ConnectionPool(
            conninfo="",
            min_size=POOL_MIN,
            max_size=POOL_MAX,
            kwargs={"autocommit": True, "row_factory": dict_row},
            # O Cloud Run congela a CPU entre requisições, então a thread que
            # mantém o pool não roda de forma confiável; validar a conexão ao
            # pegá-la é mais barato que descobrir que ela morreu no meio.
            check=ConnectionPool.check_connection,
            open=True,
        )
        self._lock = None

    def _open_sqlite(self, path):
        """Só para os testes: um arquivo (ou :memory:), sem servidor nem rede."""
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._con = sqlite3.connect(path, check_same_thread=False,
                                    isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._lock = threading.Lock()

    def _create_schema(self):
        # Em produção o esquema vem de infra/schema.sql, aplicado por quem
        # administra o banco. O usuário do serviço não tem permissão de criar
        # tabela — e é justamente isso que se quer: um serviço comprometido
        # não altera o esquema.
        if os.environ.get("MANAGED_SCHEMA", "").lower() in ("1", "true", "yes"):
            return
        id_column = ("SERIAL PRIMARY KEY" if self._postgres
                     else "INTEGER PRIMARY KEY AUTOINCREMENT")
        for statement in self.SCHEMA:
            self._count(statement.format(id_column=id_column))
        for statement in self.MIGRATIONS:
            self._count(statement)

    def close(self):
        if self._postgres:
            self._pool.close()
        else:
            self._con.close()

    # ---- execução --------------------------------------------------------

    def _rows(self, sql, params=()):
        """SELECT, ou INSERT/UPDATE com RETURNING. Devolve lista de dicts."""
        if self._postgres:
            with self._pool.connection() as con:
                with con.cursor() as cursor:
                    cursor.execute(sql.replace("?", "%s"), params)
                    return cursor.fetchall()
        with self._lock:
            return [dict(r) for r in self._con.execute(sql, params).fetchall()]

    def _count(self, sql, params=()):
        """INSERT/UPDATE/DELETE/DDL. Devolve quantas linhas mudaram."""
        if self._postgres:
            with self._pool.connection() as con:
                with con.cursor() as cursor:
                    cursor.execute(sql.replace("?", "%s"), params)
                    return cursor.rowcount
        with self._lock:
            return self._con.execute(sql, params).rowcount


class UserStore(_Store):
    """Contas de acesso ao sistema. Dono: o API Gateway.

    A senha nunca é guardada: o que fica na tabela é o hash Argon2id, que
    carrega o próprio sal e os próprios parâmetros de custo.
    """

    SCHEMA = ("""
        CREATE TABLE IF NOT EXISTS users (
            username      TEXT NOT NULL PRIMARY KEY,
            password_hash TEXT NOT NULL,
            created_at    TEXT NOT NULL
        )""",)

    def find(self, username):
        rows = self._rows(
            "SELECT username, password_hash FROM users"
            " WHERE LOWER(username) = LOWER(?)",
            (username,),
        )
        return rows[0] if rows else None

    def create(self, username, password_hash):
        """Cadastra. False se o nome já existe — sem dizer qual senha era."""
        changed = self._count(
            "INSERT INTO users (username, password_hash, created_at)"
            " VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            (username, password_hash,
             datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")),
        )
        return changed > 0

    def count(self):
        return self._rows("SELECT COUNT(*) AS n FROM users")[0]["n"]


class CardStore(_Store):
    """Dados do microsserviço de Cartões."""

    SCHEMA = ("""
        CREATE TABLE IF NOT EXISTS cards (
            name   TEXT NOT NULL,
            method INTEGER NOT NULL,
            PRIMARY KEY (name, method)
        )""",)

    def canonical_name(self, name):
        """A grafia cadastrada de um cartão, ou None se o nome não existe."""
        rows = self._rows(
            "SELECT name FROM cards WHERE LOWER(name) = LOWER(?) LIMIT 1", (name,))
        return rows[0]["name"] if rows else None

    def register_card(self, name, method):
        """Cadastra (nome, método). True se era novo, False se já existia."""
        name = self.canonical_name(name) or name
        return self._count(
            "INSERT INTO cards (name, method) VALUES (?, ?) ON CONFLICT DO NOTHING",
            (name, method),
        ) > 0

    def list_cards(self):
        """[(name, [methods])], ordenado por nome."""
        rows = self._rows("SELECT name, method FROM cards ORDER BY name, method")
        grouped = {}
        for row in rows:
            grouped.setdefault(row["name"], []).append(row["method"])
        return sorted(grouped.items())

    def card_exists(self, name, method=0):
        """method=0 verifica só o nome, ignorando crédito/débito."""
        if method:
            rows = self._rows(
                "SELECT 1 AS hit FROM cards"
                " WHERE LOWER(name) = LOWER(?) AND method = ?", (name, method))
        else:
            rows = self._rows(
                "SELECT 1 AS hit FROM cards WHERE LOWER(name) = LOWER(?)", (name,))
        return bool(rows)

    def suggest_cards(self, name, limit=3):
        """Cartões de nome parecido — cobre erro de digitação ("Nubanck")."""
        cards = self.list_cards()
        close = difflib.get_close_matches(
            name, [n for n, _ in cards], n=limit, cutoff=0.6)
        return [(n, m) for n, m in cards if n in close]


class ExpenseStore(_Store):
    """Dados do microsserviço de Gastos."""

    SCHEMA = ("""
        CREATE TABLE IF NOT EXISTS expenses (
            id          {id_column},
            product     TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            amount      DOUBLE PRECISION NOT NULL,
            card        TEXT NOT NULL,
            method      INTEGER NOT NULL,
            category    TEXT NOT NULL,
            date        TEXT NOT NULL,
            created_at  TEXT NOT NULL,
            request_id  TEXT
        )""",
        # Chave de idempotência: é o índice único que faz do reenvio de um
        # RegisterExpense um no-op em vez de um gasto duplicado.
        """
        CREATE UNIQUE INDEX IF NOT EXISTS expenses_request_id_idx
            ON expenses (request_id)""",
    )

    # A coluna nasceu depois da tabela; bancos do trabalho anterior não a têm.
    MIGRATIONS = (
        "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS request_id TEXT",
        "ALTER TABLE expenses DROP CONSTRAINT IF EXISTS expenses_card_method_fkey",
    )

    def _create_schema(self):
        if self._postgres:
            super()._create_schema()
            return
        if os.environ.get("MANAGED_SCHEMA", "").lower() in ("1", "true", "yes"):
            return
        # O SQLite não tem ADD COLUMN IF NOT EXISTS; nos testes a tabela
        # sempre nasce com a coluna, então as migrações não se aplicam.
        id_column = "INTEGER PRIMARY KEY AUTOINCREMENT"
        for statement in self.SCHEMA:
            self._count(statement.format(id_column=id_column))

    def by_request_id(self, request_id):
        """O gasto já gravado com essa chave, se houver."""
        if not request_id:
            return None
        rows = self._rows(
            "SELECT id, product, description, amount, card, method, category,"
            " date, created_at FROM expenses WHERE request_id = ?", (request_id,))
        return rows[0] if rows else None

    def insert_expense(self, product, description, amount, card, method,
                       category, date, request_id=None):
        """Insere e devolve o gasto completo (com id)."""
        created_at = datetime.datetime.now().isoformat(timespec="seconds")
        rows = self._rows(
            "INSERT INTO expenses"
            " (product, description, amount, card, method, category, date,"
            "  created_at, request_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (product, description, amount, card, method, category, date,
             created_at, request_id or None),
        )
        return {
            "id": rows[0]["id"],
            "product": product,
            "description": description,
            "amount": amount,
            "card": card,
            "method": method,
            "category": category,
            "date": date,
            "created_at": created_at,
        }

    def get_expense(self, expense_id):
        """Um gasto pelo id, ou None. Usado antes de alterar e de remover."""
        rows = self._rows(
            "SELECT id, product, description, amount, card, method, category,"
            " date, created_at FROM expenses WHERE id = ?", (expense_id,))
        return rows[0] if rows else None

    def update_expense(self, expense_id, product, description, amount, card,
                       method, category, date):
        """Regrava o gasto inteiro e devolve como ficou, ou None se não existe."""
        rows = self._rows(
            "UPDATE expenses SET product = ?, description = ?, amount = ?,"
            " card = ?, method = ?, category = ?, date = ?"
            " WHERE id = ? RETURNING created_at",
            (product, description, amount, card, method, category, date,
             expense_id),
        )
        if not rows:
            return None
        return {
            "id": expense_id,
            "product": product,
            "description": description,
            "amount": amount,
            "card": card,
            "method": method,
            "category": category,
            "date": date,
            "created_at": rows[0]["created_at"],
        }

    def delete_expense(self, expense_id):
        """True se removeu, False se o id não existia."""
        return self._count("DELETE FROM expenses WHERE id = ?", (expense_id,)) > 0

    def search_expenses(self, filters):
        where, params = _build_where(filters)
        return self._rows(
            "SELECT id, product, description, amount, card, method, category,"
            " date, created_at FROM expenses " + where
            + " ORDER BY date DESC, id DESC", params)

    def summary(self, group_by, filters):
        """[(key, total, count)] mais o total geral."""
        if group_by not in VALID_GROUPS:
            raise ValueError("group_by must be one of: " + ", ".join(VALID_GROUPS))
        where, params = _build_where(filters)
        # group_by só chega aqui depois da checagem acima, então a interpolação
        # é segura; os valores do filtro seguem parametrizados.
        rows = self._rows(
            "SELECT {0} AS key, SUM(amount) AS total, COUNT(*) AS count"
            " FROM expenses {1} GROUP BY {0} ORDER BY total DESC".format(
                group_by, where), params)
        totals = [(r["key"], r["total"], r["count"]) for r in rows]
        return totals, sum(t for _, t, _ in totals)


def _build_where(filters):
    """Constrói o WHERE a partir de um dict. Campo ausente = sem restrição."""
    clauses, params = [], []
    if filters.get("card"):
        clauses.append("LOWER(card) = LOWER(?)")
        params.append(filters["card"])
    if filters.get("method"):
        clauses.append("method = ?")
        params.append(filters["method"])
    if filters.get("category"):
        clauses.append("category = ?")
        params.append(filters["category"])
    if filters.get("start_date"):
        clauses.append("date >= ?")
        params.append(filters["start_date"])
    if filters.get("end_date"):
        clauses.append("date <= ?")
        params.append(filters["end_date"])
    if not clauses:
        return "", []
    return "WHERE " + " AND ".join(clauses), params


def today():
    return datetime.date.today().isoformat()
