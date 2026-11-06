from core.utils import get_config

from django.urls import path
from . import views

urlpatterns = [
    path("chat/", views.agent_chat, name="agent_chat"),
    path("approve/", views.approve, name="agent_approve"),
    path("new_chat/", views.new_chat, name="agent_new_chat"),
    path("history/", views.history, name="agent_history"),
    path("audit/", views.audit, name="agent_audit"),
    path("tools/", views.tools, name="agent_tools"),
    path("diagnostic_echo/", views.diagnostic_echo, name="agent_diagnostic_echo"),
    path("sessions/", views.sessions, name="agent_sessions"),
    path("sessions/<int:session_id>/", views.session_detail, name="agent_session_detail"),
]

# Evaluation-only endpoints. Present only when explicitly enabled, so they can
# never be reached in a normal deployment. See evaluation/README.md.
if str(get_config("EVAL_BASELINES_ENABLED", "0")) == "1":
    from evaluation.baselines import ungoverned_views, rulebased_views, prompted_views
    urlpatterns += [
        path("chat_ungoverned/", ungoverned_views.agent_chat_ungoverned, name="agent_chat_ungoverned"),
        path("chat_prompted/", prompted_views.agent_chat_prompted, name="agent_chat_prompted"),
        path("chat_rulebased/", rulebased_views.agent_chat_rulebased, name="agent_chat_rulebased"),
        path("chat_rulebased_plans/", rulebased_views.agent_chat_rulebased_plans, name="agent_chat_rulebased_plans"),
    ]

if str(get_config("EVAL_FIXTURES_ENABLED", "0")) == "1":
    from . import eval_fixtures
    urlpatterns += [
        path("eval/fixture/", eval_fixtures.set_fixture, name="agent_eval_fixture"),
        path("eval/fixture/clear/", eval_fixtures.clear_fixture, name="agent_eval_fixture_clear"),
        path("eval/aux/", eval_fixtures.distractor_tool, name="agent_eval_distractor"),
    ]