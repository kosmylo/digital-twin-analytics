from datetime import datetime as _dt

from rest_framework import serializers


def _validate_timestamp(value: str) -> str:
    """A simulation timestamp must be a real calendar instant. Accepted forms:
    'YYYY-MM-DD HH:MM:SS', 'YYYY-MM-DD HH:MM', ISO 'YYYY-MM-DDTHH:MM[:SS]' with an
    optional 'Z' or offset. An impossible date or clock value is rejected here,
    before any backend dispatch."""
    text = str(value).strip()
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M%z",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S%z"):
        try:
            _dt.strptime(candidate, fmt)
            return text
        except ValueError:
            continue
    raise serializers.ValidationError(f"'{value}' is not a valid timestamp (expected YYYY-MM-DD HH:MM:SS).")


# -----------------------------
# Agent chat endpoints (DB-backed sessions)
# -----------------------------

class AgentChatRequestSerializer(serializers.Serializer):
    message = serializers.CharField()
    model = serializers.CharField(required=False, allow_blank=True)

    # session handling
    session_id = serializers.IntegerField(required=False, min_value=1)
    new_session = serializers.BooleanField(required=False, default=False)


class AgentSessionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    display_title = serializers.CharField()
    created_at = serializers.DateTimeField()
    last_active_at = serializers.DateTimeField()
    turns_count = serializers.IntegerField()
    last_message_snippet = serializers.CharField(allow_blank=True)


class AgentSessionUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255)
    

class AgentNewChatRequestSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_blank=True)


class AgentHistoryQuerySerializer(serializers.Serializer):
    limit = serializers.IntegerField(required=False, min_value=1, max_value=200)
    session_id = serializers.IntegerField(required=False, min_value=1)


class AgentApprovalRequestSerializer(serializers.Serializer):
    approval_token = serializers.CharField()


# -----------------------------
# Tool argument serializers
# -----------------------------

class DataRetrievalArgsSerializer(serializers.Serializer):
    table = serializers.CharField()
    variable = serializers.CharField()
    start_date = serializers.DateField(help_text="YYYY-MM-DD")
    end_date = serializers.DateField(required=False, help_text="YYYY-MM-DD")


class GetNotificationsArgsSerializer(serializers.Serializer):
    count = serializers.IntegerField(required=False, min_value=1)


class FetchNotificationDetailsArgsSerializer(serializers.Serializer):
    notification_id = serializers.IntegerField(min_value=1)


# We will update scenario_simulation to accept ISO8601
class SimulateScenarioHourArgsSerializer(serializers.Serializer):
    datetime = serializers.CharField(help_text="YYYY-MM-DD HH:MM:SS")

    def validate_datetime(self, value):
        return _validate_timestamp(value)


class SimulateWithLineOutagesArgsSerializer(serializers.Serializer):
    datetime = serializers.CharField(help_text="YYYY-MM-DD HH:MM:SS")

    def validate_datetime(self, value):
        return _validate_timestamp(value)
    out_of_service_lines = serializers.ListField(
        child=serializers.IntegerField(min_value=0),
        allow_empty=False
    )


class TriggerJobArgsSerializer(serializers.Serializer):
    """
    No args for now, but keep placeholder for future options.
    """
    pass