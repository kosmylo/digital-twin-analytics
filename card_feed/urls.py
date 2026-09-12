from django.urls import path
import card_feed.views as views

urlpatterns = [
    path('get_notifications/', views.get_notifications, name = 'get_notifications'),
    path('trigger_day_ahead_load_forecast/', views.trigger_day_ahead_load_forecast, name='trigger_day_ahead_load_forecast'),
    path('fetch_notification_details/', views.fetch_notification_details, name='fetch_notification_details'),
    path('trigger_security_classification_forecast/', views.trigger_security_classification_forecast, name='trigger_security_classification_forecast'),
    path('backfill_day_ahead_total_load_forecasts/', views.backfill_day_ahead_total_load_forecasts, name='backfill_day_ahead_total_load_forecasts'),
    path('backfill_day_ahead_n1_security_classifications/', views.backfill_day_ahead_n1_security_classifications, name='backfill_day_ahead_n1_security_classifications'),
]