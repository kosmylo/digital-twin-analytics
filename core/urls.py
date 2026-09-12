from django.contrib import admin
from django.urls import path, include
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
    SpectacularRedocView,
)

urlpatterns = [
    path('admin/', admin.site.urls),  # Django admin route
    path('api/auth/', include('authentication.urls')), 
    path('api/data_analytics/', include('data_analytics.urls')), 
    path('api/scenario_simulation/', include('scenario_simulation.urls')),
    path('api/card_feed/', include('card_feed.urls')),
    path("api/agent/", include("agent_gateway.urls")),
    # OpenAPI schema + docs
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
]
