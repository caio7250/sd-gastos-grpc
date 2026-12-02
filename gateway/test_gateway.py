#!/usr/bin/env python3
"""Testes do Gateway contra os dois microsserviços de verdade."""

import os
import sys

# Os microsserviços ficam em ../server; o teste os sobe no mesmo processo.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

os.environ.update(JWT_SECRET="test-secret-with-at-least-32-bytes!",
                  BOOTSTRAP_USER="demo", BOOTSTRAP_PASSWORD="demo-password",
                  USERS_SQLITE=":memory:")
# O teste exercita o caminho offline da interpretação: sem chave, POST
# /nlu/interpret usa o interpretador por regras e não toca a rede.
os.environ.pop("ANTHROPIC_API_KEY", None)

from test_services import start_services  # noqa: E402


def run():
    _, _, stop, _, addresses = start_services()
    # O Gateway descobre os serviços pelo ambiente; aponta para as portas
    # efêmeras antes de importar o app.
    os.environ["CARDS_ADDR"] = addresses["cards"]
    os.environ["EXPENSES_ADDR"] = addresses["expenses"]
    try:
        check()
    finally:
        stop()


def check():
    from fastapi.testclient import TestClient
    import app as gateway

    client = TestClient(gateway.app)

    # --- autenticação ------------------------------------------------------
    assert client.get("/cards").status_code == 401                    # sem token
    assert client.get("/cards", headers={"Authorization": "Bearer lixo"}).status_code == 401
    assert client.post("/auth/token", json={"username": "demo",
                                            "password": "errada"}).status_code == 401
    # Usuário que não existe: mesma resposta de senha errada, sem revelar
    # quais nomes estão cadastrados.
    assert client.post("/auth/token", json={"username": "ninguem",
                                            "password": "x"}).status_code == 401
    login = client.post("/auth/token", json={"username": "demo",
                                             "password": "demo-password"})
    assert login.status_code == 200, login.text
    auth = {"Authorization": "Bearer " + login.json()["access_token"]}

    # --- cadastro de conta --------------------------------------------------
    nova = client.post("/auth/register", json={"username": "contadora",
                                               "password": "senha-bem-longa"})
    assert nova.status_code == 201, nova.text
    # Nome repetido não vira outra conta nem sobrescreve a senha.
    assert client.post("/auth/register", json={"username": "contadora",
                                               "password": "outra"}).status_code == 409
    entrou = client.post("/auth/token", json={"username": "contadora",
                                              "password": "senha-bem-longa"})
    assert entrou.status_code == 200, entrou.text

    # A senha nunca é guardada em texto: o que está no banco é um hash Argon2.
    guardado = gateway.users().find("contadora")["password_hash"]
    assert guardado.startswith("$argon2id$"), guardado[:20]
    assert "senha-bem-longa" not in guardado

    # Rota pública continua aberta.
    assert client.get("/health").status_code == 200

    # --- validação: 400, e nada chega aos serviços --------------------------
    bad = [
        {},                                                              # tudo ausente
        {"name": "Nubank"},                                              # sem método
        {"name": "   ", "method": "CREDIT"},                             # nome em branco
        {"name": "Nubank", "method": "PIX"},                             # método inválido
    ]
    for body in bad:
        response = client.post("/cards", json=body, headers=auth)
        assert response.status_code == 400, (body, response.status_code, response.text)

    response = client.post("/cards", content=b"{nao e json", headers=auth)
    assert response.status_code == 400, response.text

    # --- cartões: 201 ao criar, 200 quando já existia ----------------------
    assert client.post("/cards", json={"name": "Nubank", "method": "CREDIT"},
                       headers=auth).status_code == 201
    again = client.post("/cards", json={"name": "nubank", "method": "CREDIT"},
                        headers=auth)
    assert again.status_code == 200 and not again.json()["created"], again.text

    cards = client.get("/cards", headers=auth).json()["cards"]
    assert cards == [{"name": "Nubank", "methods": ["CREDIT"]}], cards

    valid = client.get("/cards/validate", params={"name": "NUBANK", "method": "CREDIT"},
                       headers=auth).json()
    assert valid["exists"] and valid["name"] == "Nubank", valid

    # --- gastos ------------------------------------------------------------
    expense = {"product": "teclado", "amount": 89.9, "card": "nubank",
               "method": "CREDIT", "category": "technology", "date": "2026-09-24"}
    created = client.post("/expenses", json=expense, headers=auth)
    assert created.status_code == 201, created.text
    assert created.json()["expense"]["card"] == "Nubank"

    for field, value in (("amount", 0), ("amount", -5), ("category", "hackeado"),
                         ("date", "24/09/2026"), ("product", "")):
        response = client.post("/expenses", json=dict(expense, **{field: value}),
                               headers=auth)
        assert response.status_code == 400, (field, value, response.text)

    # Cartão que não existe: validação de negócio, feita pelo serviço de Cartões.
    unknown = client.post("/expenses", json=dict(expense, card="Bradesco"), headers=auth)
    assert unknown.status_code == 400 and "Bradesco" in unknown.json()["detail"], unknown.text

    found = client.get("/expenses", params={"card": "nubank"}, headers=auth).json()
    assert [e["product"] for e in found["expenses"]] == ["teclado"], found

    summary = client.get("/expenses/summary", params={"group_by": "method"},
                         headers=auth).json()
    assert summary == {"totals": [{"key": "credit", "total": 89.9, "count": 1}],
                       "grand_total": 89.9}, summary

    assert client.get("/expenses/summary", params={"group_by": "amount"},
                      headers=auth).status_code == 400
    assert client.get("/expenses", params={"start_date": "ontem"},
                      headers=auth).status_code == 400

    # --- alteração e remoção ------------------------------------------------
    expense_id = created.json()["expense"]["id"]
    client.post("/cards", json={"name": "Nubank", "method": "DEBIT"}, headers=auth)

    edited = client.put("/expenses/%d" % expense_id,
                        json=dict(expense, product="mouse", amount=120.0,
                                  method="DEBIT"), headers=auth)
    assert edited.status_code == 200, edited.text
    assert edited.json()["expense"]["product"] == "mouse", edited.text

    # A alteração está no banco, não só na resposta.
    stored = client.get("/expenses", headers=auth).json()["expenses"]
    assert [e["product"] for e in stored] == ["mouse"], stored

    # Mesma validação de payload do POST, e 400 para cartão inexistente.
    assert client.put("/expenses/%d" % expense_id,
                      json=dict(expense, amount=0), headers=auth).status_code == 400
    assert client.put("/expenses/%d" % expense_id,
                      json=dict(expense, card="Bradesco"),
                      headers=auth).status_code == 400
    assert client.put("/expenses/9999", json=expense, headers=auth).status_code == 404
    assert client.put("/expenses/0", json=expense, headers=auth).status_code == 400

    # Sem token, alterar e remover também param na borda.
    assert client.put("/expenses/%d" % expense_id, json=expense).status_code == 401
    assert client.delete("/expenses/%d" % expense_id).status_code == 401

    assert client.delete("/expenses/%d" % expense_id, headers=auth).status_code == 200
    assert client.get("/expenses", headers=auth).json()["expenses"] == []
    assert client.delete("/expenses/%d" % expense_id, headers=auth).status_code == 404

    # --- idempotência: o mesmo request_id não grava duas vezes --------------
    import expenses_pb2
    pedido = expenses_pb2.RegisterExpenseRequest(
        product="assinatura", amount=29.9, card="Nubank",
        method=expenses_pb2.CREDIT, category="leisure", date="2026-11-02",
        request_id="chave-fixa-de-teste")
    antes = len(client.get("/expenses", headers=auth).json()["expenses"])
    primeiro = gateway.expenses().RegisterExpense(pedido)
    segundo = gateway.expenses().RegisterExpense(pedido)
    assert primeiro.ok and segundo.ok
    assert primeiro.expense.id == segundo.expense.id, "o reenvio duplicou o gasto"
    depois = len(client.get("/expenses", headers=auth).json()["expenses"])
    assert depois == antes + 1, (antes, depois)
    client.delete("/expenses/%d" % primeiro.expense.id, headers=auth)

    # --- listas fechadas publicadas para a interface ------------------------
    assert client.get("/meta").status_code == 401
    facts = client.get("/meta", headers=auth).json()
    assert facts["methods"] == ["CREDIT", "DEBIT"], facts
    assert "technology" in facts["categories"] and "this_month" in facts["periods"]
    assert facts["nlu"]["enabled"] is False   # sem ANTHROPIC_API_KEY neste teste

    # --- linguagem natural --------------------------------------------------
    assert client.post("/nlu/interpret", json={"text": "oi"}).status_code == 401
    assert client.post("/nlu/interpret", json={"text": ""},
                       headers=auth).status_code == 400
    assert client.post("/nlu/interpret", json={}, headers=auth).status_code == 400

    said = client.post("/nlu/interpret",
                       json={"text": "gastei 67 reais num teclado no crédito do Nubank"},
                       headers=auth)
    assert said.status_code == 200, said.text
    body = said.json()
    assert body["action"] == "register_expense" and body["status"] == "ok", body
    assert body["interpreter"] == "offline", body
    recorded = body["result"]["expense"]
    assert recorded["amount"] == 67.0 and recorded["card"] == "Nubank", recorded
    # O gasto foi mesmo para o banco, pelo mesmo RPC que a rota POST /expenses usa.
    assert len(client.get("/expenses", headers=auth).json()["expenses"]) == 1

    # Cartão que não existe não vira gasto: volta pedindo correção, com opções.
    missing = client.post("/nlu/interpret",
                          json={"text": "gastei 30 reais de uber no crédito do Bradesco"},
                          headers=auth).json()
    assert missing["status"] == "needs_card", missing
    assert missing["pending"]["amount"] == 30.0, missing
    assert len(client.get("/expenses", headers=auth).json()["expenses"]) == 1

    asked = client.post("/nlu/interpret", json={"text": "resumo por método"},
                        headers=auth).json()
    assert asked["action"] == "summary" and asked["result"]["group_by"] == "method", asked


if __name__ == "__main__":
    run()
    print("all checks passed")
