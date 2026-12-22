#!/usr/bin/env bash
#
# Interactive installer for the OlleBo mapserver on a local machine via Docker.
# Writes .env, creates host data directories, and brings the stack up.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

err()  { printf '\033[31m%s\033[0m\n' "$*" >&2; }
info() { printf '\033[36m%s\033[0m\n' "$*"; }
ok()   { printf '\033[32m%s\033[0m\n' "$*"; }

# --- prerequisites -----------------------------------------------------------

if ! command -v docker >/dev/null 2>&1; then
  err "docker is not installed or not on PATH. Install Docker first: https://docs.docker.com/get-docker/"
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  err "docker compose v2 is required but not available. Install Docker Desktop or the docker-compose-plugin package."
  exit 1
fi

info "Installing the OlleBo mapserver in: $repo_root"
echo

# --- existing .env -----------------------------------------------------------

env_file="$repo_root/.env"
if [[ -f "$env_file" ]]; then
  read -r -p ".env already exists. Overwrite? [y/N] " overwrite
  if [[ ! "$overwrite" =~ ^[Yy]$ ]]; then
    info "Keeping existing .env. Skipping prompts."
    skip_prompts=1
  else
    skip_prompts=0
  fi
else
  skip_prompts=0
fi

# --- prompts -----------------------------------------------------------------

prompt() {
  # prompt VAR_NAME "Question" "default"
  local var="$1" question="$2" default="${3:-}" answer=""
  if [[ -n "$default" ]]; then
    read -r -p "$question [$default]: " answer
    answer="${answer:-$default}"
  else
    read -r -p "$question: " answer
  fi
  printf -v "$var" '%s' "$answer"
}

if [[ "$skip_prompts" -eq 0 ]]; then
  echo "Paste values from your ollebo.com mapserver entry. Press enter to skip or accept defaults."
  echo

  prompt OLLEBO_SERVER_ID  "OLLEBO_SERVER_ID (from ollebo.com)" ""
  prompt OLLEBO_KEY        "OLLEBO_KEY (from ollebo.com)" ""
  prompt PUBLIC_HOSTNAME   "PUBLIC_HOSTNAME (e.g. abcde.ms.ollebo.com; blank for a local trial)" ""
  prompt ADMIN_PASSWORD    "ADMIN_PASSWORD for the web UI (blank to generate one)" ""
  if [[ -z "$ADMIN_PASSWORD" ]]; then
    ADMIN_PASSWORD="$(head -c 18 /dev/urandom | base64 | tr '+/' '-_')"
    info "Admin password: $ADMIN_PASSWORD (saved in .env)"
  fi

  (umask 077; printf '%s\n' \
    "# Written by install/docker-install.sh" \
    "ADMIN_PASSWORD=${ADMIN_PASSWORD}" \
    "PUBLIC_HOSTNAME=${PUBLIC_HOSTNAME}" \
    "OLLEBO_SERVER_ID=${OLLEBO_SERVER_ID}" \
    "OLLEBO_KEY=${OLLEBO_KEY}" > "$env_file")
  chmod 600 "$env_file"
  ok "Wrote $env_file"
fi

# --- host data directories ---------------------------------------------------

for dir in maps cogs db; do
  if [[ ! -d "$repo_root/$dir" ]]; then
    mkdir -p "$repo_root/$dir"
    ok "Created $repo_root/$dir"
  fi
done

# --- bring up the stack ------------------------------------------------------

echo
info "Building images and starting containers (docker compose up -d --build)..."
docker compose up -d --build

echo
ok "Mapserver is up."
echo
echo "  Web UI:           http://localhost/admin  (or https://<PUBLIC_HOSTNAME>/admin)"
echo "  Drop .tif files:  $repo_root/maps/"
echo
echo "Stop with:    docker compose down"
echo "Restart with: docker compose up -d"
echo "Logs:         docker compose logs -f"
