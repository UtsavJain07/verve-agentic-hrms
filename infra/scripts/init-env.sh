#!/bin/sh
# Create a local .env for the docker compose stack, with freshly generated secrets.
#
# Usage: infra/scripts/init-env.sh [target-file]      (default: .env)
#
# An existing file is never overwritten. Ports and the compose project name can be
# chosen through the environment, for example:
#   COMPOSE_PROJECT_NAME=verve-2 VERVE_WEB_PORT=3100 infra/scripts/init-env.sh
set -eu

target="${1:-.env}"
if [ -e "$target" ]; then
  echo "$target already exists, leaving it unchanged."
  exit 0
fi

# Hex secrets are safe inside URLs, Makefiles and compose interpolation.
new_secret() {
  openssl rand -hex 24
}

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
DATABASE_URL=postgresql://verve_app:$app_password@localhost:$db_port/verve
REDIS_URL=redis://localhost:$redis_port/0
API_BASE_URL=http://localhost:$api_port
EOF
echo "Created $target with new local secrets (compose project: $project)."
