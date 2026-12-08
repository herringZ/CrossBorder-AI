#!/usr/bin/env bash
# TASK-09 deploy-time migration wrapper (Linux). Pass-through to deploy_migrate.py.
#   ./deploy_migrate.sh --require-backup --backup-manifest /var/backups/mysql/x.manifest.json --json
#   ./deploy_migrate.sh --dry-run
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${CB_PYTHON:-$(command -v python3 || command -v python || true)}"
exec "$PYTHON" "$SCRIPT_DIR/deploy_migrate.py" "$@"
