#!/bin/bash
set -euo pipefail
echo "entrypoint: $*"

# Optional scheduled jobs (only when the container is started with "cron").
if [ "${1:-}" = cron ]; then
  env >> /etc/environment
  python manage.py crontab add
fi

# Wait for both databases: the measurement store (default) and the application
# database (backend_db) that owns users, sessions, audit records, generated
# forecasts and the shared cache table.
python - <<'PY'
import os, sys, time
import django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
django.setup()
from django.db import connections
for alias in ("default", "backend_db"):
    for attempt in range(60):
        try:
            connections[alias].cursor().execute("SELECT 1")
            print(f"database {alias}: ready")
            break
        except Exception as exc:
            if attempt == 59:
                print(f"database {alias}: not reachable ({exc})"); sys.exit(1)
            time.sleep(2)
PY

# Migrations are committed with the release; a clean install must not generate new ones.
python manage.py migrate --noinput --database=default
python manage.py migrate --noinput --database=backend_db
python manage.py createcachetable --database=backend_db
exec "$@"
