# Oberfläche: Build mit Node, Auslieferung mit nginx ohne root (UID 101, Port 8080 im Container).
# Pakete nur aus package-lock.json (npm ci, Prüfsummen); Basis-Images per Digest, Aktualisierung über Dependabot.
FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS bau
WORKDIR /app
COPY client/package.json client/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY client/ ./
# Lizenz und Hinweise der Pachtverwaltung: das Build legt sie als LICENSE.txt/NOTICE.txt neben index.html
COPY LICENSE NOTICE /
# Handbuch der Hilfe: Kapitel 3 der Dokumentation im Kern (Import ../../../kern/docs aus src/hilfe)
COPY kern/docs/03-web-bedienung.md /kern/docs/03-web-bedienung.md
RUN npm run build

# Mainline: erhält Sicherheitskorrekturen von nginx zuerst (1.30.6 der Stable-Reihe hatte offene kritische Lücken)
FROM nginxinc/nginx-unprivileged:1.31-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
# Sicherheitsupdates der Alpine-Pakete, die nach dem Basis-Image erschienen sind (CI-Job „images“ prüft mit Trivy)
USER root
RUN apk upgrade --no-cache
USER 101
COPY client/nginx-grenzen.conf /etc/nginx/conf.d/00-grenzen.conf
COPY client/nginx.conf /etc/nginx/conf.d/default.conf
COPY client/nginx-orte.conf /etc/nginx/orte.conf
COPY client/nginx-sicherheit.conf /etc/nginx/sicherheit.conf
COPY --from=bau /app/dist /usr/share/nginx/html
