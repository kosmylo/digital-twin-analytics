from django.urls import path
import scenario_simulation.views as views

urlpatterns = [
    path('network_topology/', views.network_topology, name = 'network_topology'),
    path('simulate_scenario_hour/', views.simulate_scenario_hour, name = 'simulate_scenario_hour'),
    path('simulate_with_line_outages/', views.simulate_with_line_outages, name = 'simulate_with_line_outages')
]