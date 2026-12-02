-- Papéis do banco para desenvolvimento (docker compose).
--
-- As senhas aqui são locais e públicas de propósito: este arquivo nunca vai
-- para a nuvem. No Cloud SQL os mesmos papéis nascem com senhas geradas, que
-- ficam no Secret Manager.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'cards_app') THEN
        CREATE ROLE cards_app LOGIN PASSWORD 'senha-local-do-compose';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'expenses_app') THEN
        CREATE ROLE expenses_app LOGIN PASSWORD 'senha-local-do-compose';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gateway_app') THEN
        CREATE ROLE gateway_app LOGIN PASSWORD 'senha-local-do-compose';
    END IF;
END
$$;
