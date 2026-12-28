#!/usr/bin/env bash
# Tools the checks need on a Linux CI runner (Ubuntu 24.04), each pinned and checked against its
# published SHA-256. Used by .github/workflows/ci.yml and nightly.yml; works on any Ubuntu machine.
#
#   tools/ci/setup-linux.sh gitleaks postgres postgrest
#
#   gitleaks   gitleaks 8.30.1                                   -> KALMEX_GITLEAKS
#   postgres   PostgreSQL 16 with pgvector 0.8 (PGDG packages)  -> KALMEX_PG_BIN
#   postgrest  PostgREST 16.3 (the version S01 tested with)     -> KALMEX_POSTGREST_BIN
#
# The variables go to $GITHUB_ENV when it is set, otherwise they are printed as export lines.
set -euo pipefail

GITLEAKS_VERSION=8.30.1
GITLEAKS_SHA256=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
POSTGREST_VERSION=16.3
POSTGREST_SHA256=4eb414eb948c8800863cc8c9896a17b611b2dccf9ff581f4d57f42ec9ccee40d
PG_MAJOR=16

TOOLS="${RUNNER_TEMP:-/tmp}/kalmex-tools"
mkdir -p "$TOOLS"

export_var() {
  if [ -n "${GITHUB_ENV:-}" ]; then echo "$1=$2" >> "$GITHUB_ENV"; else echo "export $1=$2"; fi
}

fetch() {   # url sha256 file
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet -
}

for tool in "$@"; do
  case "$tool" in
    gitleaks)
      fetch "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
        "$GITLEAKS_SHA256" "$TOOLS/gitleaks.tar.gz"
      tar -xzf "$TOOLS/gitleaks.tar.gz" -C "$TOOLS" gitleaks
      export_var KALMEX_GITLEAKS "$TOOLS/gitleaks"
      "$TOOLS/gitleaks" version
      ;;
    postgrest)
      fetch "https://github.com/PostgREST/postgrest/releases/download/v${POSTGREST_VERSION}/postgrest-v${POSTGREST_VERSION}-linux-static-x86-64.tar.xz" \
        "$POSTGREST_SHA256" "$TOOLS/postgrest.tar.xz"
      tar -xJf "$TOOLS/postgrest.tar.xz" -C "$TOOLS"
      export_var KALMEX_POSTGREST_BIN "$TOOLS/postgrest"
      "$TOOLS/postgrest" --version || true
      ;;
    postgres)
      # The live database runs pgvector 0.7 or newer; Ubuntu's own package is 0.6, so use PGDG's.
      # (adds the PGDG repository and runs apt-get update; safe to run when it is already there)
      sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y >/dev/null
      # tzdata-legacy: PostgreSQL reads the system's time zones here, and Ubuntu keeps the older names (Asia/Calcutta,
      # Europe/Kiev) in a package of their own. Browsers still send them, and the database Kalmex ships knows them.
      sudo apt-get install -y -qq "postgresql-${PG_MAJOR}" "postgresql-${PG_MAJOR}-pgvector" tzdata-legacy >/dev/null
      # db/cluster.py runs throwaway servers as this user; Debian's builds keep their socket here.
      sudo mkdir -p /var/run/postgresql && sudo chmod a+rwx /var/run/postgresql
      export_var KALMEX_PG_BIN "/usr/lib/postgresql/${PG_MAJOR}/bin"
      "/usr/lib/postgresql/${PG_MAJOR}/bin/postgres" --version
      dpkg -s "postgresql-${PG_MAJOR}-pgvector" | grep '^Version'
      ;;
    *)
      echo "unknown tool: $tool" >&2
      exit 2
      ;;
  esac
done
