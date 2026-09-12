from rest_framework import serializers
from .models import SimulationNotification

class SimulationNotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = SimulationNotification
        fields = ['id', 'timestamp', 'simulation_timestamp', 'message', 'priority']