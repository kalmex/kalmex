FROM busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478 AS shell
FROM python:3.12.11-alpine3.22@sha256:efcdfa6a6b2fd2afb9c7dfa9a5b288a6f68338b5cfdebe6b637d986067d85757
COPY --from=shell /bin/busybox /startup/sh
# Vendor images do not all ship a shell or Python, and their C libraries differ.
# The shell is the static musl busybox (the glibc one needs glibc 2.38, newer than
# the database image has). The init image seeds a read-only runtime volume with
# its pinned interpreter and musl loader.
RUN mkdir -p /startup/runtime /startup/python \
    && cp -a /lib/. /usr/lib/. /startup/runtime/ \
    && cp -a /usr/local/lib /startup/python/ \
    && cp /usr/local/bin/python3.12 /startup/python/python3.12
WORKDIR /app
ENV PYTHONPATH=/app
COPY deploy/self-host/bootstrap.py ./deploy/self-host/
COPY tools/self_host/installation_config.py tools/self_host/restore_state.py tools/self_host/restore_messages.py tools/self_host/restore_message_catalog.json ./tools/self_host/
CMD ["python", "deploy/self-host/bootstrap.py"]
