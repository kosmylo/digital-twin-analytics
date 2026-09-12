from django.db import models

class SimulationNotification(models.Model):
    PRIORITY_LEVELS = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
    ]

    timestamp = models.DateTimeField(auto_now_add=True)
    simulation_timestamp = models.DateTimeField()
    message = models.TextField()
    priority = models.CharField(max_length=10, choices=PRIORITY_LEVELS, default='medium')

    class Meta:
        unique_together = ('message', 'simulation_timestamp')

    def __str__(self):
        return f"[{self.priority.upper()}] {self.message} at {self.timestamp}"
    
class DayAheadTotalLoadForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)  
    total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)  

    class Meta:
        db_table = "day_ahead_total_load_forecast"

class N1DayAheadClassification(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    label = models.CharField(max_length=10)
    p_insecure = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True) # Probability that the hour is insecure
    class Meta:
        db_table = "n1_day_ahead_classification"