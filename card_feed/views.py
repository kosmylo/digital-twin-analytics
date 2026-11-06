from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from agent_gateway.permissions import IsOperatorOrDeveloper
from rest_framework.response import Response
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from .models import SimulationNotification, DayAheadTotalLoadForecast, N1DayAheadClassification
from .serializers import SimulationNotificationSerializer
from django.utils.dateparse import parse_datetime
from . utils import (
    day_ahead_total_load_forecast,
    day_ahead_n1_security_classification,
    run_day_ahead_total_load_forecast_for_day,
    run_day_ahead_n1_security_classification_for_day,
)
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_notifications(request):
    """
    Retrieve a specified number of simulation notifications.
    """
    # Get the 'count' parameter from the query string
    count = request.GET.get('count')

    # Validate the 'count' parameter
    if count is not None:
        try:
            count = int(count)
            if count <= 0:
                return Response({'error': 'Count must be a positive integer.'}, status=400)
        except ValueError:
            return Response({'error': 'Count must be an integer.'}, status=400)
    else:
        count = None  # No limit if 'count' is not provided

    # Retrieve notifications, ordered by most recent
    notifications = SimulationNotification.objects.all().order_by('-timestamp')
    if count is not None:
        notifications = notifications[:count]

    serializer = SimulationNotificationSerializer(notifications, many=True)
    
    return Response(serializer.data)

def _job_response(job, produced, day):
    """Outcome of an on-demand job: 200 when it produced its output for the
    forecast day, 422 when it was skipped or failed (details in the server log)."""
    body = {"job": job, "forecast_day": day.isoformat(), "produced": bool(produced)}
    if produced:
        return Response(body, status=200)
    body["error"] = "The job produced no output for the forecast day (missing input data or a job error; see the server log)."
    return Response(body, status=422)


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsOperatorOrDeveloper])
def trigger_day_ahead_load_forecast(request):
    """
    Triggering manually the day_ahead_total_load_forecast cronjob. The response
    states whether a forecast was produced: 200 when it was, 422 when the job was
    skipped for missing inputs or failed, so an approved execution reports its
    real outcome.
    """
    produced, day = day_ahead_total_load_forecast()
    return _job_response("day_ahead_total_load_forecast", produced, day)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def fetch_notification_details(request):
    """
    Retrieve details related to the notification with specific id.
    Supports:
      - "Total load day-ahead forecasts were generated."
      - "N-1 day-ahead security classifications were generated."
    """
    notification_id = request.GET.get('notification_id')
    logger.info(f"Notification id: {notification_id}.")

    try:
        notification = get_object_or_404(SimulationNotification, id=notification_id)
        logger.info(f"Notification: {notification}.")
        logger.info(f"Notification timestamp: {notification.simulation_timestamp}.")

        start_ts = notification.simulation_timestamp
        end_ts = start_ts + timedelta(hours=24)

        # --- Case 1: LSTM day-ahead total load forecast ---
        if notification.message == "Total load day-ahead forecasts were generated.":
            forecasts = (DayAheadTotalLoadForecast.objects
                         .filter(timestamp__gte=start_ts, timestamp__lt=end_ts)
                         .order_by('timestamp')
                         .values('timestamp', 'total_load'))

            forecasts_list = [
                {"timestamp": rec['timestamp'].isoformat(), "total_load": float(rec['total_load'])}
                for rec in forecasts
            ]
            logger.info(f"Forecasts list: {forecasts_list}.")

            response_data = {
                "figure_label": "Day Ahead Total Load Forecast",
                "x_axis_label": "timestamp",
                "y_axis_label": "Total load (MW)",
                "data": forecasts_list
            }
            return JsonResponse(response_data, safe=False, status=200)

        # --- Case 2: RF N-1 day-ahead security classification ---
        if notification.message == "N-1 day-ahead security classifications were generated.":
            classifications = (N1DayAheadClassification.objects
                               .filter(timestamp__gte=start_ts, timestamp__lt=end_ts)
                               .order_by('timestamp')
                               .values('timestamp', 'label', 'p_insecure'))

            cls_list = [
                {
                    "timestamp": rec['timestamp'].isoformat(),
                    "label": rec['label'],
                    "p_insecure": float(rec['p_insecure']) if rec['p_insecure'] is not None else None
                }
                for rec in classifications
            ]
            logger.info(f"N-1 classification list: {cls_list}.")

            response_data = {
                "figure_label": "N-1 Day-Ahead Security Classification",
                "x_axis_label": "timestamp",
                "y_axis_label": "Probability of insecurity",
                "data": cls_list
            }
            return JsonResponse(response_data, safe=False, status=200)

        # Fallback for other notifications
        return JsonResponse([], safe=False, status=200)

    except Exception as e:
        logger.exception("Error in fetch_notification_details")
        return JsonResponse({"error": f"An error occurred: {str(e)}"}, status=500)
    
@api_view(['POST'])
@permission_classes([IsAuthenticated, IsOperatorOrDeveloper])
def trigger_security_classification_forecast(request):
    """
    Triggering manually the day_ahead_n1_security_classification cronjob, with the
    same outcome reporting as the load-forecast trigger.
    """
    produced, day = day_ahead_n1_security_classification()
    return _job_response("day_ahead_n1_security_classification", produced, day)

@api_view(['POST'])
@permission_classes([IsAuthenticated, IsOperatorOrDeveloper])
def backfill_day_ahead_total_load_forecasts(request):
    """
    Backfill day-ahead total load forecasts from 2025-01-01 (UTC) until today (UTC) by default.

    Optional JSON body:
      {
        "start_date": "2025-01-01",
        "end_date": "2026-01-08"
      }
    Dates are interpreted as UTC calendar days.
    """
    body = request.data or {}
    start_date_str = body.get("start_date", "2025-01-01")
    end_date_str = body.get("end_date", None)

    try:
        start_day = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        end_day = datetime.utcnow().date() if not end_date_str else datetime.strptime(end_date_str, "%Y-%m-%d").date()
    except ValueError:
        return Response({"error": "Invalid date format. Use YYYY-MM-DD."}, status=400)

    if start_day > end_day:
        return Response({"error": "start_date must be <= end_date."}, status=400)

    total_days = (end_day - start_day).days + 1
    successes = 0
    skipped = 0
    failed_days = []

    for i in range(total_days):
        day = start_day + timedelta(days=i)
        try:
            ok = run_day_ahead_total_load_forecast_for_day(day)
            if ok:
                successes += 1
            else:
                skipped += 1
        except Exception as e:
            logger.exception(f"Backfill failed for {day}: {e}")
            failed_days.append(str(day))

    return Response(
        {
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "total_days": total_days,
            "successes": successes,
            "skipped_missing_data": skipped,
            "failed_days": failed_days,
        },
        status=200
    )

@api_view(['POST'])
@permission_classes([IsAuthenticated, IsOperatorOrDeveloper])
def backfill_day_ahead_n1_security_classifications(request):
    """
    Backfill day-ahead N-1 security classifications from 2025-01-01 (UTC) until today (UTC) by default.

    Optional JSON body:
      {
        "start_date": "2025-01-01",
        "end_date": "2026-01-08"
      }
    Dates are interpreted as UTC calendar days.
    """
    body = request.data or {}
    start_date_str = body.get("start_date", "2025-01-01")
    end_date_str = body.get("end_date", None)

    try:
        start_day = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        end_day = datetime.utcnow().date() if not end_date_str else datetime.strptime(end_date_str, "%Y-%m-%d").date()
    except ValueError:
        return Response({"error": "Invalid date format. Use YYYY-MM-DD."}, status=400)

    if start_day > end_day:
        return Response({"error": "start_date must be <= end_date."}, status=400)

    total_days = (end_day - start_day).days + 1
    successes = 0
    skipped = 0
    failed_days = []

    for i in range(total_days):
        day = start_day + timedelta(days=i)
        try:
            ok = run_day_ahead_n1_security_classification_for_day(day)
            if ok:
                successes += 1
            else:
                skipped += 1
        except Exception as e:
            logger.exception(f"N-1 backfill failed for {day}: {e}")
            failed_days.append(str(day))

    return Response(
        {
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "total_days": total_days,
            "successes": successes,
            "skipped_missing_data": skipped,
            "failed_days": failed_days,
        },
        status=200
    )
