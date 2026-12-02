# Frontend: o Node compila, o nginx serve. A imagem final não tem Node nem
# node_modules — só os arquivos estáticos e o servidor que os publica.
FROM node:20-alpine AS build
WORKDIR /app
COPY web/package.json web/package-lock.json ./
RUN npm ci --silent
COPY web/ ./
RUN npm run build

# Variante sem privilégios da imagem oficial: roda como uid 101 e escuta em
# 8080, que é o que o Cloud Run espera.
FROM nginxinc/nginx-unprivileged:1.27-alpine

COPY --from=build /app/dist /usr/share/nginx/html
# O nginx desta imagem aplica envsubst nos arquivos de templates/ ao subir,
# que é como a URL do Gateway entra sem reconstruir a imagem.
COPY build/nginx.conf.template /etc/nginx/templates/default.conf.template

ENV PORT=8080 \
    GATEWAY_URL=http://gateway:8000 \
    GATEWAY_HOST=gateway

EXPOSE 8080
