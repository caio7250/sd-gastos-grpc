# API Gateway.
FROM python:3.12-slim AS stubs
RUN pip install --no-cache-dir grpcio-tools
WORKDIR /src
COPY proto/ ./proto/
RUN python -m grpc_tools.protoc -I proto \
      --python_out=. --grpc_python_out=. proto/expenses.proto

FROM python:3.12-slim

COPY gateway/requirements.txt /tmp/requirements.txt
# O setuptools fica: o namespace google.protobuf depende dele para ser
# importável, e removê-lo quebra o gRPC em tempo de execução.
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
 && rm -rf /root/.cache /tmp/requirements.txt \
 && find /usr/local/lib/python3.12/site-packages -name "tests" -type d \
      -prune -exec rm -rf {} + 2>/dev/null || true

WORKDIR /app
COPY --from=stubs /src/expenses_pb2.py /src/expenses_pb2_grpc.py ./
COPY gateway/app.py ./
COPY language/ ./language/
# O Gateway é dono da tabela de usuários, então precisa do store — e só dele.
COPY server/database.py ./server/database.py

RUN useradd --system --no-create-home --uid 10001 app
USER app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app:/app/server \
    PORT=8080 \
    REQUIRE_POSTGRES=true

EXPOSE 8080
# Um worker por contêiner: quem escala é o Cloud Run, subindo instâncias.
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8080}"]
