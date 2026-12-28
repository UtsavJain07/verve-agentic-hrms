#!/bin/sh
# Create a local .env for the docker compose stack, with freshly generated secrets.
#
# Usage: infra/scripts/init-env.sh [target-file]      (default: .env)
#
# An existing file is never overwritten: values already in it are kept, and only the keys a newer
# version needs are appended (so a .env from an earlier release keeps working). A new file talks
# to the fake AI models (LLM_MODE=fake), so a fresh clone works without any account; an existing
# file keeps whatever mode it has. Ports and the compose project name can be chosen through the
# environment, for example:
#   COMPOSE_PROJECT_NAME=verve-2 VERVE_WEB_PORT=3100 infra/scripts/init-env.sh
set -eu

target="${1:-.env}"

# Hex secrets are safe inside URLs, Makefiles and compose interpolation.
new_secret() {
  openssl rand -hex 24
}

# Signing and encryption keys: 32 random bytes.
new_key() {
  openssl rand -hex 32
}

# Appends NAME=VALUE to an existing file that has no NAME yet.
added=""
add_missing() {
  if ! grep -q "^$1=" "$target"; then
    printf '%s=%s\n' "$1" "$2" >> "$target"
    added="$added $1"
  fi
}

if [ -e "$target" ]; then
  # Start appended keys on a new line even if the file doesn't end with one.
  if [ -s "$target" ] && [ -n "$(tail -c 1 "$target")" ]; then
    printf '\n' >> "$target"
  fi
  add_missing JWT_SECRET "$(new_key)"
  add_missing BFF_SHARED_SECRET "$(new_key)"
  add_missing SESSION_SECRET "$(new_key)"
  add_missing GRAFANA_ADMIN_PASSWORD "$(new_secret)"
  if [ -n "$added" ]; then
    echo "Added to $target:$added (existing values unchanged)."
  else
    echo "$target already has every setting, leaving it unchanged."
  fi
  exit 0
fi

project="${COMPOSE_PROJECT_NAME:-verve}"
db_port="${VERVE_DB_PORT:-5432}"
redis_port="${VERVE_REDIS_PORT:-6379}"
api_port="${VERVE_API_PORT:-8000}"
web_port="${VERVE_WEB_PORT:-3000}"
postgres_password="$(new_secret)"
owner_password="$(new_secret)"
app_password="$(new_secret)"

# The file holds secrets, so only the current user may read it.
umask 077
# The text below is expanded by the shell (for the secrets), so a backtick in it would run a command.
cat > "$target" <<EOF
# Local settings created by infra/scripts/init-env.sh. Never commit this file.
# Every variable is documented in .env.example.
COMPOSE_PROJECT_NAME=$project
VERVE_DB_PORT=$db_port
VERVE_REDIS_PORT=$redis_port
VERVE_API_PORT=$api_port
VERVE_WEB_PORT=$web_port
POSTGRES_PASSWORD=$postgres_password
VERVE_OWNER_PASSWORD=$owner_password
VERVE_APP_PASSWORD=$app_password
APP_PROFILE=dev
LLM_MODE=fake
DATABASE_URL=postgresql://verve_app:$app_password@localhost:$db_port/verve
REDIS_URL=redis://localhost:$redis_port/0
API_BASE_URL=http://localhost:$api_port
JWT_SECRET=$(new_key)
BFF_SHARED_SECRET=$(new_key)
SESSION_SECRET=$(new_key)
# Grafana's admin password, for make obs (Grafana at http://localhost:3001, user admin).
GRAFANA_ADMIN_PASSWORD=$(new_secret)
# The assistant's limits, with their defaults (see .env.example).
# AGENT_MAX_ACTIVE_RUNS=2
# AGENT_ACTIVE_SECONDS=90
# AGENT_THREAD_RETENTION_DAYS=90
# AGENT_FAULTS=
# The resume guard's flag threshold, with its default (see .env.example).
# GUARD_FLAG_THRESHOLD=0.5
# The MCP server, with its defaults (see .env.example). The local stack derives both public
# addresses from the ports above when they are unset.
# MCP_ENABLED=true
# PUBLIC_API_URL=http://localhost:8000
# PUBLIC_WEB_URL=http://localhost:3000
# MCP_ALLOWED_HOSTS=localhost:8000,127.0.0.1:8000
# MCP_ALLOWED_ORIGINS=
# Where the API and the worker write their spans; the local stack sets a folder in its containers.
# TRACE_DIR=
# Export to Langfuse, off until all four are set (see .env.example).
# LANGFUSE_PUBLIC_KEY=
# LANGFUSE_SECRET_KEY=
# LANGFUSE_BASE_URL=https://cloud.langfuse.com
# LANGFUSE_PROJECT_ID=
# Metrics, off by default; make obs switches them on for its own run.
# METRICS_ENABLED=false
# METRICS_TOKEN=
# Tracing (LANGSMITH_TRACING, LANGCHAIN_TRACING_V2) must stay unset: the API refuses to start.
EOF
echo "Created $target with new local secrets (compose project: $project)."
