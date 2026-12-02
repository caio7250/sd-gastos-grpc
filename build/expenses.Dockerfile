# Microsserviço de Gastos.
FROM python:3.12-slim AS stubs
RUN pip install --no-cache-dir grpcio-tools
WORKDIR /src
COPY proto/ ./proto/
RUN python -m grpc_tools.protoc -I proto \
      --python_out=. --grpc_python_out=. proto/expenses.proto

FROM python:3.12-slim

# As dependências mudam menos que o código: instalá-las antes aproveita o
# cache de camadas em toda reconstrução.
COPY server/requirements.txt /tmp/requirements.txt
# O setuptools fica: o namespace google.protobuf depende dele para ser
# importável, e removê-lo quebra o gRPC em tempo de execução.
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
 && rm -rf /root/.cache /tmp/requirements.txt \
 && find /usr/local/lib/python3.12/site-packages -name "tests" -type d \
      -prune -exec rm -rf {} + 2>/dev/null || true

WORKDIR /app
COPY --from=stubs /src/expenses_pb2.py /src/expenses_pb2_grpc.py ./
COPY server/common.py server/database.py server/expenses_service.py ./

# Conta sem privilégios: o processo não precisa de root, e um contêiner que
# roda como root transforma qualquer falha de execução remota em root.
RUN useradd --system --no-create-home --uid 10001 app
USER app

# PORT é o contrato do Cloud Run: ele define a variável e espera o processo
# escutando nela. Declará-la aqui faz a imagem se comportar igual fora dele.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    GRPC_HOST=0.0.0.0 \
    PORT=8080 \
    REQUIRE_POSTGRES=true

EXPOSE 8080
CMD ["python", "expenses_service.py"]
