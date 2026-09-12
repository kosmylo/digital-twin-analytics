from django.urls import path
import data_analytics.views as views

urlpatterns = [
    path('get_tables_and_variables/', views.get_tables_and_variables, name = 'get_tables_and_variables'),
    path('data_retrieval/', views.data_retrieval, name = 'data_retrieval')
]