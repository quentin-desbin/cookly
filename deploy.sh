#!/usr/bin/env bash
# ThermoFrigo — manual pull deployment on q1.
#
# Usage (from your workstation, Tailscale VPN active):
#   ssh q1 /opt/thermo-frigo/repo/deploy.sh
#
# No self-hosted GitHub runner (public repo), no timer, no inbound port:
# q1 pulls main, rebuilds, health-checks, and rolls back on failure.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PRIVATE_DIR="${THERMOFRIGO_PRIVATE_DIR:-/opt/thermo-frigo/private}"
HEALTH_URL="http://127.0.0.1:18080/healthz"
export THERMOFRIGO_PRIVATE_DIR="$PRIVATE_DIR"

log() { printf '[deploy] %s\n' "$*"; }
die() { printf '[deploy] ERREUR: %s\n' "$*" >&2; exit 1; }

cd "$REPO_DIR"

# One deployment at a time.
exec 9>"$REPO_DIR/.deploy.lock"
flock -n 9 || die "un déploiement est déjà en cours"

command -v git >/dev/null || die "git introuvable"
command -v docker >/dev/null || die "docker introuvable"
docker compose version >/dev/null 2>&1 || die "docker compose introuvable"

for f in gemini_api_key app_password session_secret mcp_token cookidoo.env; do
    [ -f "$PRIVATE_DIR/$f" ] || die "secret manquant: $PRIVATE_DIR/$f (voir README)"
done

# Clean checkout on main only: never deploy local edits.
branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "main" ] || die "branche actuelle '$branch', déploiement depuis main uniquement"
if [ -n "$(git status --porcelain)" ]; then
    die "checkout sale sur q1, corrige ou stash avant de déployer"
fi

previous="$(git rev-parse HEAD)"
log "commit actuel: $previous"

log "récupération de main…"
git fetch --quiet origin main
git merge --ff-only --quiet origin/main
current="$(git rev-parse HEAD)"
log "commit cible: $current"

deploy() {
    docker compose pull --quiet cookidoo-mcp
    docker compose up -d --build
}

healthy() {
    local deadline=$((SECONDS + 90))
    while [ "$SECONDS" -lt "$deadline" ]; do
        if curl -fsS --max-time 4 "$HEALTH_URL" >/dev/null 2>&1; then
            return 0
        fi
        sleep 3
    done
    return 1
}

log "déploiement…"
if deploy && healthy; then
    log "OK — ThermoFrigo répond sur $HEALTH_URL (commit $current)"
    docker compose ps
    exit 0
fi

log "échec du healthcheck, retour arrière vers $previous…"
git reset --hard --quiet "$previous"
if deploy && healthy; then
    die "nouvelle version rejetée, ancienne version restaurée ($previous)"
fi
die "rollback en échec aussi — intervention manuelle requise (docker compose logs)"
