# API und Worker der Web-Anwendung. Build-Kontext ist das Repository (Fachdienste und Basisschema aus dem Kern,
# Submodul kern/, #426):
#   docker build -f server/Dockerfile .                      → Betrieb: ohne Tests und Testwerkzeuge
#   docker build -f server/Dockerfile --target entwicklung . → mit Tests (Demo-Umgebung: make web-test, e2e, Lasttest)
# Läuft als eigener Benutzer (UID 10001); Programmdateien gehören root und sind für ihn nur lesbar.
# Python-Pakete nur aus den Lock-Dateien mit Prüfsummen (requirements*.txt, erzeugen mit `make web-lock`).
# Basis-Image per Digest festgelegt; Aktualisierungen schlägt Dependabot vor (.github/dependabot.yml).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS basis
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 \
    HOME=/home/pacht XDG_CACHE_HOME=/tmp/cache
# Texterkennung für Vertragsscans und die Volltextsuche (#309): Tesseract mit deutschem Sprachpaket; Pango und
# Schriften für WeasyPrint. Bewusst ohne Ghostscript (Pillow würde damit sonst EPS-Bilder rastern).
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-deu \
       libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core fonts-liberation2 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 pacht \
    && useradd --system --uid 10001 --gid pacht --home-dir /home/pacht --create-home --shell /usr/sbin/nologin pacht \
    && install -d -o pacht -g pacht -m 0750 /var/cache/pacht-karten
WORKDIR /app
COPY server/requirements.txt server/
RUN pip install --require-hashes --no-deps -r server/requirements.txt
# Kern: Fachdienste, Basisschema (Ausgangsstand der Migration 0001) und Laufzeit-DDL – über PYTHONPATH, ohne Build
COPY kern/pachtkern kern/pachtkern
# Lizenz und Hinweise (Apache-2.0 verlangt sie bei Weitergabe des Images): Anwendung und Kern
COPY LICENSE NOTICE ./
COPY kern/LICENSE kern/NOTICE kern/
COPY server/pyproject.toml server/
COPY server/pachtserver server/pachtserver
COPY server/migrationen server/migrationen
ENV PYTHONPATH=/app/server:/app/kern PACHT_KARTEN_ZWISCHENSPEICHER=/var/cache/pacht-karten
WORKDIR /app/server
# mehrere Prozesse (Lasttest #274/#283): Anzahl über PACHT_API_PROZESSE, Anhaltswert = CPU-Kerne.
# Kennzahlen (#46): die Prozesse schreiben ihre Zähler nach PROMETHEUS_MULTIPROC_DIR (in /tmp, beim Start geleert),
# /metrics fasst sie zusammen. Nur für die API gesetzt – Worker und Einrichtung brauchen das Verzeichnis nicht.
CMD ["sh", "-c", "export PROMETHEUS_MULTIPROC_DIR=/tmp/pacht-kennzahlen && rm -rf \"$PROMETHEUS_MULTIPROC_DIR\" && mkdir -p \"$PROMETHEUS_MULTIPROC_DIR\" && exec uvicorn pachtserver.main:app --host 0.0.0.0 --port 8000 --workers ${PACHT_API_PROZESSE:-2}"]

# Demo-Umgebung und CI: zusätzlich pytest/httpx und die Tests (make web-test, Wegwerf-Mandanten der e2e-Tests)
FROM basis AS entwicklung
COPY server/requirements-test.txt /app/server/
RUN pip install --require-hashes --no-deps -r requirements-test.txt
COPY server/tests tests
USER 10001:10001

# Betrieb (Standardziel): ohne Testpakete und Tests
FROM basis AS betrieb
USER 10001:10001
