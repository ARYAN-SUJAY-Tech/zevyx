#!/usr/bin/env bash
# Guided install on one server with Docker Compose.
#
#   ./setup.sh              # asks a few questions, then starts the gateway
#   ./setup.sh --no-start   # only writes .env
#
# Writes .env with random secrets, starts the signed release image and creates
# the first owner. It never overwrites an existing .env.
set -euo pipefail
cd "$(dirname "$0")"

IMAGE="ghcr.io/aryan-sujay-tech/zevyx:1.3.0"
start=yes
case "${1:-}" in
  "") ;;
  --no-start) start=no ;;
  *) sed -n '2,8p' "$0"; exit 2 ;;
esac

fail() { echo "ERROR: $*" >&2; exit 1; }
domain="" tools="" organization="" email=""
ask() { # ask VARIABLE "question"
  read -r -p "$2 " "${1?}" || fail "no answer given"
}

if [[ -e .env ]]; then
  fail ".env already exists, so the gateway is already set up here. Edit .env and run: docker compose up -d"
fi
command -v openssl >/dev/null || fail "openssl is needed to generate secrets"
if [[ $start == yes ]]; then
  docker compose version >/dev/null 2>&1 || fail "Docker with the Compose plugin is needed: https://docs.docker.com/engine/install/"
  docker info >/dev/null 2>&1 || fail "Docker is not running, or you may not use it (try: sudo ./setup.sh)"
fi

echo "ZEVYX setup"
echo
echo "1. Address. On a public server, enter the domain name that points to it."
echo "   Leave it empty to use the gateway on this computer only."
ask domain "   Domain:"
domain=${domain,,}
if [[ -n $domain && ! $domain =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]]; then
  fail "enter a domain name only, such as gateway.acme.example"
fi

echo
echo "2. Tool servers. Enter the addresses of the MCP servers your agents will use,"
echo "   separated by spaces, such as https://mcp.vendor.example. You can add more later."
ask tools "   Tool servers:"
destinations=""
set -f
for tool in $tools; do
  tool=${tool%/}
  [[ $tool =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] ||
    fail "'$tool' must look like https://host, without a path"
  destinations+="${destinations:+,}\"$tool\""
done
set +f

echo
echo "3. You, the first owner. You will sign in to the console with this email."
ask organization "   Organization name:"
[[ -n $organization ]] || fail "enter an organization name"
ask email "   Your email:"
[[ $email =~ ^[^[:space:]@\|]+@[^[:space:]@\|]+$ ]] || fail "enter a valid email address"

if [[ -n $domain ]]; then
  app_env=production host=$domain console=https://$domain
  files=compose.yaml:compose.tls.yaml
else
  app_env=local host=localhost:8000 console=http://localhost:8000
  files=compose.yaml
fi

# Created first with private permissions: it holds secrets.
(umask 077 && set -o noclobber && cat >.env <<ENV
# Written by setup.sh. Never commit this file. Reference: docs/configuration.md
# After a change, run: docker compose up -d
COMPOSE_FILE=$files
ASG_IMAGE=$IMAGE
POSTGRES_PASSWORD=$(openssl rand -hex 32)
MCP_CURSOR_SECRET=$(openssl rand -hex 32)
APP_ENV=$app_env
ASG_DOMAIN=$domain
MCP_ALLOWED_HOSTS=["$host"]
MCP_ALLOWED_ORIGINS=["$console"]
UPSTREAM_ALLOWED_DESTINATIONS=[$destinations]
# "local": built-in email and password sign-in. "oidc": your identity provider.
ADMIN_LOGIN=local
ENV
)
echo
echo "Wrote .env with new random secrets."

owner=(docker compose exec -T api python -m app.cli.local_admin create-owner
  --organization "$organization" --email "$email")
if [[ $start == no ]]; then
  echo "Start the gateway, then create the owner:"
  echo "  docker compose pull && docker compose up -d --no-build"
  printf '  '; printf '%q ' "${owner[@]}"; echo
  exit 0
fi

echo "Starting the gateway..."
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker compose pull
docker compose up -d --no-build
echo
"${owner[@]}"
echo
echo "Console: $console/admin"
if [[ -n $domain ]]; then
  echo "(The HTTPS certificate can take a minute. Ports 80 and 443 must be open.)"
fi
