from django.conf import settings
from django.db import models


class AgentChatSession(models.Model):
    """
    Persistent chat session per user (DB-backed).
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="agent_sessions")
    created_at = models.DateTimeField(auto_now_add=True)
    last_active_at = models.DateTimeField(auto_now=True)

    # optional title for UI
    title = models.CharField(max_length=255, blank=True, null=True)

    def __str__(self):
        return f"AgentChatSession(user={self.user_id}, id={self.id})"


class AgentChatTurn(models.Model):
    """
    Stores user+assistant messages (DB-backed history).
    """
    ROLE_CHOICES = [
        ("user", "user"),
        ("assistant", "assistant"),
        ("tool", "tool"),
        ("system", "system"),
    ]

    session = models.ForeignKey(AgentChatSession, on_delete=models.CASCADE, related_name="turns")
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    content = models.TextField()

    # optionally store structured info for tool turns
    meta = models.JSONField(blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"AgentChatTurn(session={self.session_id}, role={self.role})"


class AgentAction(models.Model):
    """
    Audit row for each tool call and/or final response.
    Keep payloads compact.
    """
    ACTION_TYPES = [
        ("tool_call", "tool_call"),
        ("final", "final"),
        ("blocked", "blocked"),
        ("error", "error"),
        ("approval", "approval"),
    ]

    session = models.ForeignKey(AgentChatSession, on_delete=models.CASCADE, related_name="actions")
    action_type = models.CharField(max_length=16, choices=ACTION_TYPES)

    tool_name = models.CharField(max_length=128, blank=True, null=True)
    tool_args = models.JSONField(blank=True, null=True)

    ok = models.BooleanField(default=True)
    status_code = models.IntegerField(default=0)
    duration_ms = models.IntegerField(default=0)

    result_summary = models.TextField(blank=True, null=True)
    error = models.TextField(blank=True, null=True)

    # Execution phase of the action ("chat": proposed and executed inside the
    # chat loop; "approve": executed through /approve/ under a consumed token)
    # and the digest of the approval token that authorized it, so that every
    # side-effect execution is bound to its approval event in the audit trail.
    phase = models.CharField(max_length=16, default="chat")
    approval_ref = models.CharField(max_length=32, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"AgentAction({self.action_type}, tool={self.tool_name}, ok={self.ok})"