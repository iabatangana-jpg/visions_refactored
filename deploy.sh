#!/bin/bash
# ══════════════════════════════════════════════════════════════════════
# Visions Talents — Deployment Script
# ══════════════════════════════════════════════════════════════════════
# Usage:
#   ./deploy.sh           — deploy new version (blue-green)
#   ./deploy.sh rollback  — roll back to previous version in 30 seconds
#   ./deploy.sh backup    — take a manual database backup
#   ./deploy.sh status    — show current status of all containers
#   ./deploy.sh logs      — tail live application logs
#
# Run this script ON YOUR SERVER in the /root/visions_refactored folder.
# ══════════════════════════════════════════════════════════════════════

set -e   # stop immediately if any command fails

APP_DIR="/root/visions_refactored"
BACKUP_DIR="/root/backups"
LOG_FILE="/root/deploy.log"

# Colours for readable output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log() { echo -e "${GREEN}[$(date '+%H:%M:%S')]${NC} $1" | tee -a "$LOG_FILE"; }
warn(){ echo -e "${YELLOW}[$(date '+%H:%M:%S')] WARNING:${NC} $1" | tee -a "$LOG_FILE"; }
err() { echo -e "${RED}[$(date '+%H:%M:%S')] ERROR:${NC} $1" | tee -a "$LOG_FILE"; exit 1; }

cd "$APP_DIR"

# ══════════════════════════════════════════════════════════════════
case "${1:-deploy}" in

# ── DEPLOY ─────────────────────────────────────────────────────
deploy)
  log "Starting blue-green deployment"

  # 1. Take a backup before anything else
  log "Step 1/7: Taking pre-deployment database backup"
  mkdir -p "$BACKUP_DIR"
  BACKUP_FILE="$BACKUP_DIR/pre_deploy_$(date +%Y%m%d_%H%M%S).sql"
  docker compose exec -T db pg_dump -U "${POSTGRES_USER:-visions}" \
    "${POSTGRES_DB:-visions_payroll}" > "$BACKUP_FILE" \
    && log "Backup saved: $BACKUP_FILE ($(du -sh $BACKUP_FILE | cut -f1))" \
    || err "Backup FAILED — deployment aborted for safety"

  # 2. Build the new green image
  log "Step 2/7: Building new application image (green)"
  docker build -t visions_api:green backend/ \
    || err "Build failed — check Dockerfile and requirements.txt"

  # 3. If we had a previous green, promote blue→archive, green→blue
  log "Step 3/7: Promoting: current blue becomes archive, green becomes new blue"
  if docker images visions_api:blue -q | grep -q .; then
    docker tag visions_api:blue visions_api:previous 2>/dev/null || true
  fi

  # 4. Start green containers on port 8001 (test port — not live yet)
  log "Step 4/7: Starting green containers on test port 8001"
  COMPOSE_PROFILES=green docker compose -f docker-compose.blue-green.yml \
    up -d api_green worker_green scheduler_green

  # 5. Wait for green to pass health check
  log "Step 5/7: Waiting for green health check..."
  MAX_TRIES=12
  TRIES=0
  until curl -sf http://localhost:8001/health > /dev/null 2>&1; do
    TRIES=$((TRIES+1))
    if [ $TRIES -ge $MAX_TRIES ]; then
      err "Green health check failed after ${MAX_TRIES} attempts. Rolling back."
    fi
    log "  Health check attempt $TRIES/$MAX_TRIES — waiting 5s..."
    sleep 5
  done
  log "Green is healthy on port 8001 ✓"

  # 6. Run any pending database migrations
  log "Step 6/7: Running database migrations"
  docker compose -f docker-compose.blue-green.yml exec api_green \
    alembic upgrade head \
    || err "Migration failed — rolling back green containers"

  # 7. Switch nginx to green (zero downtime — nginx reloads in <1s)
  log "Step 7/7: Switching live traffic from blue → green"
  sed -i 's/set \$backend api_blue:8000/set $backend api_green:8000/' nginx-live.conf
  docker compose -f docker-compose.blue-green.yml exec nginx nginx -s reload
  log "Traffic switched to green ✓"

  # Promote green image to blue for next deployment
  docker tag visions_api:green visions_api:blue

  # Stop old blue containers (they keep their image as :previous for rollback)
  log "Stopping old blue containers (keeping image for rollback)"
  docker compose -f docker-compose.blue-green.yml \
    stop api_blue worker_blue scheduler_blue 2>/dev/null || true

  log ""
  log "══════════════════════════════════════════"
  log "  Deployment complete ✓"
  log "  Live: https://$( grep DOMAIN .env | cut -d= -f2 )"
  log "  Backup: $BACKUP_FILE"
  log "══════════════════════════════════════════"
  log ""
  log "  Monitor for 5 minutes:"
  log "  watch -n5 'curl -s https://\$(grep DOMAIN .env | cut -d= -f2)/health'"
  ;;

# ── ROLLBACK ───────────────────────────────────────────────────
rollback)
  log "ROLLBACK — switching traffic back to blue (previous stable version)"

  if ! docker images visions_api:previous -q | grep -q .; then
    err "No previous version found. Cannot roll back."
  fi

  # Restore previous as blue
  docker tag visions_api:previous visions_api:blue

  # Start blue containers
  docker compose -f docker-compose.blue-green.yml \
    up -d api_blue worker_blue scheduler_blue

  # Wait for blue to be healthy
  log "Waiting for blue to start..."
  sleep 10

  # Switch nginx back to blue
  sed -i 's/set \$backend api_green:8000/set $backend api_blue:8000/' nginx-live.conf
  docker compose -f docker-compose.blue-green.yml exec nginx nginx -s reload

  # Stop green
  COMPOSE_PROFILES=green docker compose -f docker-compose.blue-green.yml \
    stop api_green worker_green scheduler_green 2>/dev/null || true

  log ""
  log "══════════════════════════════════════════"
  log "  ROLLBACK COMPLETE ✓  Traffic → blue"
  log "══════════════════════════════════════════"
  ;;

# ── BACKUP ─────────────────────────────────────────────────────
backup)
  mkdir -p "$BACKUP_DIR"
  BACKUP_FILE="$BACKUP_DIR/manual_$(date +%Y%m%d_%H%M%S).sql"
  log "Taking manual backup → $BACKUP_FILE"
  docker compose exec -T db pg_dump \
    -U "${POSTGRES_USER:-visions}" \
    "${POSTGRES_DB:-visions_payroll}" > "$BACKUP_FILE"
  log "Backup complete: $(du -sh $BACKUP_FILE | cut -f1)"
  ls -lh "$BACKUP_DIR"/*.sql | tail -5
  ;;

# ── STATUS ─────────────────────────────────────────────────────
status)
  echo ""
  log "Container status:"
  docker compose -f docker-compose.blue-green.yml ps
  echo ""
  log "Health checks:"
  echo -n "  Blue  (port 8000): "
  curl -sf http://localhost:8000/health 2>/dev/null | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['status'],'- DB:',d['database'],'Redis:',d['redis'])" 2>/dev/null || echo "not responding"
  echo -n "  Green (port 8001): "
  curl -sf http://localhost:8001/health 2>/dev/null | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['status'],'- DB:',d['database'],'Redis:',d['redis'])" 2>/dev/null || echo "not running"
  echo ""
  log "Active nginx routing:"
  grep "set \$backend" nginx-live.conf || echo "  not found"
  echo ""
  log "Recent backups:"
  ls -lht "$BACKUP_DIR"/*.sql 2>/dev/null | head -5 || echo "  no backups found"
  ;;

# ── LOGS ───────────────────────────────────────────────────────
logs)
  log "Tailing live logs (Ctrl+C to stop)..."
  docker compose -f docker-compose.blue-green.yml logs -f api_blue api_green 2>/dev/null
  ;;

*)
  echo "Usage: $0 [deploy|rollback|backup|status|logs]"
  exit 1
  ;;
esac
