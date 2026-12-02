-- Esquema da aplicação e as permissões de cada serviço.
--
-- As tabelas são criadas aqui, por quem administra o banco, e não pelos
-- serviços: assim cada serviço conecta com um usuário que só tem permissão
-- de ler e escrever na própria tabela, sem poder criar nem alterar nada.
--
-- Os três papéis precisam existir antes. No docker compose quem os cria é o
-- roles-dev.sql; no Cloud SQL, o script de provisionamento, com senhas
-- geradas e guardadas no Secret Manager.
--
--   psql "$URL" -f infra/schema.sql

-- ---------------------------------------------------------------- cartões
CREATE TABLE IF NOT EXISTS cards (
    name   TEXT    NOT NULL,
    method INTEGER NOT NULL,          -- 1 = CREDIT, 2 = DEBIT (enum do .proto)
    PRIMARY KEY (name, method)
);

-- ----------------------------------------------------------------- gastos
CREATE TABLE IF NOT EXISTS expenses (
    id          SERIAL PRIMARY KEY,
    product     TEXT             NOT NULL,
    description TEXT             NOT NULL DEFAULT '',
    amount      DOUBLE PRECISION NOT NULL,
    card        TEXT             NOT NULL,   -- sem FK: ver README
    method      INTEGER          NOT NULL,
    category    TEXT             NOT NULL,
    date        TEXT             NOT NULL,   -- AAAA-MM-DD
    created_at  TEXT             NOT NULL,
    request_id  TEXT
);

-- Chave de idempotência: é este índice que faz do reenvio de um
-- RegisterExpense um no-op em vez de um gasto duplicado.
CREATE UNIQUE INDEX IF NOT EXISTS expenses_request_id_idx
    ON expenses (request_id);

CREATE INDEX IF NOT EXISTS expenses_date_idx     ON expenses (date);
CREATE INDEX IF NOT EXISTS expenses_card_idx     ON expenses (LOWER(card));
CREATE INDEX IF NOT EXISTS expenses_category_idx ON expenses (category);

-- --------------------------------------------------------------- usuários
CREATE TABLE IF NOT EXISTS users (
    username      TEXT NOT NULL PRIMARY KEY,
    password_hash TEXT NOT NULL,      -- Argon2id; a senha nunca é guardada
    created_at    TEXT NOT NULL
);

-- ------------------------------------------------------------ permissões
-- Cada serviço enxerga só a sua tabela. Um serviço comprometido não lê nem
-- escreve os dados dos outros, e nenhum deles pode alterar o esquema.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

GRANT USAGE ON SCHEMA public TO cards_app, expenses_app, gateway_app;

GRANT SELECT, INSERT, UPDATE, DELETE ON cards    TO cards_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON expenses TO expenses_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON users    TO gateway_app;

-- O id do gasto vem de uma sequência; sem USAGE nela, o INSERT falha.
GRANT USAGE, SELECT ON SEQUENCE expenses_id_seq TO expenses_app;
