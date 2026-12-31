FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY LICENSE NOTICE THIRD-PARTY-LICENSES VERSION /app/
COPY backend /app/backend
COPY db /app/db
COPY supabase /app/supabase
COPY tools/recovery /app/tools/recovery
COPY tools/self_host /app/tools/self_host
COPY tools/journeys/chat_front_fake.py /app/tools/journeys/chat_front_fake.py
COPY deploy/self-host /app/deploy/self-host
# a forgotten password without mail: one command for every system and every folder (tools/self_host/reset_password.py)
RUN printf '#!/bin/sh\nexec /startup/sh /startup-entrypoint.sh backend python -m tools.self_host.reset_password\n' > /usr/local/bin/kalmex-password && chmod 755 /usr/local/bin/kalmex-password
ENV PYTHONPATH=/app:/app/backend PYTHONUNBUFFERED=1 KALMEX_PG_BIN=/usr/bin
WORKDIR /app/backend
