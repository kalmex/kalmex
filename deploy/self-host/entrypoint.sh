#!/bin/sh
set -eu
service="$1"
shift
startup=/startup
read_state() {
    service_name="$1"
    set -- "$startup"/runtime/ld-musl-*.so.1
    PYTHONHOME="$startup/python" PYTHONPATH=/startup-code PYTHONDONTWRITEBYTECODE=1 \
        "$1" --library-path "$startup/runtime:$startup/python/lib" "$startup/python/python3.12" \
        -m tools.self_host.restore_state "$service_name"
}
read_state "$service"
case "$service" in
    db)
        if [ -f /secrets/db.env ]; then
            . /secrets/db.env
        fi
        ;;
    *) . "/secrets/$service.env" ;;
esac
if [ "$service" = auth ]; then
    read -r GOTRUE_PASSWORD_MIN_LENGTH < /password-minimum
    case "$GOTRUE_PASSWORD_MIN_LENGTH" in *[!0-9]*|'') exit 1 ;; esac
    export GOTRUE_PASSWORD_MIN_LENGTH
fi
exec "$@"
