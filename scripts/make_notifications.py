"""Notifications of an evaluation instance, produced by the system's own jobs.

The notification tasks read the most recent simulation notifications of the
application database. A fresh evaluation instance has none, so this script
creates them the way the deployed system does: it runs the day-ahead load
forecast and the day-ahead N-1 security classification on the loaded
measurement snapshot for every day of a period, and each job that produces its
output writes its notification (one per job and day). With --simulation-hour,
it also runs the operator's snapshot power flow at that UTC hour of every day,
which writes a notification for every voltage violation and line overload it
finds. The result depends only on the snapshot, the bundled models and the
network, so the same period gives the same notifications.

Run it on the evaluation instance after the snapshot is loaded and the instance
points at it, then add the notifications to the snapshot, which restores them
before every campaign entry:

    docker compose exec django_app python scripts/make_notifications.py \\
        --start 2025-12-28 --end 2026-01-06 --confirm-evaluation-instance
    docker compose exec django_app python scripts/snapshot.py notifications --snapshot data/snapshot

It first deletes every notification of the application database.
"""

import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", required=True, help="first day, YYYY-MM-DD, inside the snapshot")
    ap.add_argument("--end", required=True, help="last day, YYYY-MM-DD (inclusive)")
    ap.add_argument("--simulation-hour", type=int, default=None,
                    help="also run the operator's snapshot power flow at this UTC hour of every day")
    ap.add_argument("--confirm-evaluation-instance", action="store_true")
    args = ap.parse_args()
    if not args.confirm_evaluation_instance:
        raise SystemExit("make_notifications deletes every notification of the application database; "
                         "run it on the evaluation instance only, with --confirm-evaluation-instance")

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
    import django
    django.setup()
    from django.db import connections, router
    from card_feed.models import SimulationNotification
    from card_feed.utils import run_day_ahead_n1_security_classification_for_day, run_day_ahead_total_load_forecast_for_day

    alias = router.db_for_write(SimulationNotification)
    table = SimulationNotification._meta.db_table
    with connections[alias].cursor() as cur:
        if connections[alias].vendor == "postgresql":
            cur.execute(f'TRUNCATE "{table}" RESTART IDENTITY')
        else:
            cur.execute(f'DELETE FROM "{table}"')

    client = None
    if args.simulation_hour is not None:
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        user = get_user_model().objects.filter(role__in=["Operator", "Developer"]).order_by("id").first()
        if user is None:
            raise SystemExit("--simulation-hour needs an Operator or Developer account on the instance")
        from django.conf import settings
        # The in-process request must name a host the instance accepts.
        host = next((h for h in settings.ALLOWED_HOSTS if h != "*" and not h.startswith(".")), "localhost")
        client = APIClient(HTTP_HOST=host)
        client.force_authenticate(user)

    day, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    while day <= end:
        forecast = bool(run_day_ahead_total_load_forecast_for_day(day))
        security = bool(run_day_ahead_n1_security_classification_for_day(day))
        line = f"{day}  load forecast {'yes' if forecast else 'skipped'}  N-1 classification {'yes' if security else 'skipped'}"
        if client is not None:
            ts = datetime(day.year, day.month, day.day, args.simulation_hour, tzinfo=timezone.utc)
            r = client.get("/api/scenario_simulation/simulate_scenario_hour/",
                           {"datetime": ts.strftime("%Y-%m-%d %H:%M:%S"), "persist_notifications": "true"})
            line += f"  power flow {ts:%H:%M} status {r.status_code}"
        print(line)
        day += timedelta(days=1)
    n = SimulationNotification.objects.count()
    by_priority = {p: SimulationNotification.objects.filter(priority=p).count() for p in ("high", "medium", "low")}
    print(f"notifications: {n} {by_priority}")
    if n < 10:
        print("warning: the notification tasks ask for up to 10 notifications; extend the period")


if __name__ == "__main__":
    main()
