# This is an auto-generated Django model module.
# You'll have to do the following manually to clean this up:
#   * Rearrange models' order
#   * Make sure each model has one field with primary_key=True
#   * Make sure each ForeignKey and OneToOneField has `on_delete` set to the desired behavior
#   * Remove `managed = False` lines if you wish to allow Django to create, modify, and delete the table
# Feel free to rename the models, but don't rename db_table values or field names.
from django.db import models


class ActualGenerationPerGenerationUnit(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    point_id = models.TextField()
    value = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'actual_generation_per_generation_unit'
        unique_together = (('timestamp', 'point_id'),)


class ActualGenerationPerType(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    fossil_brown_coal_lignite = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    fossil_gas = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    fossil_oil = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    hydro_pumped_storage = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    hydro_water_reservoir = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    solar = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    wind_onshore = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'actual_generation_per_type'


class CrossborderFlows(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    gr_al = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    al_gr = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    gr_bg = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    bg_gr = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    gr_it = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    it_gr = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    gr_mk = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    mk_gr = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    gr_tr = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    tr_gr = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'crossborder_flows'


class DayAheadPrices(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    price = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'day_ahead_prices'


class GenerationForecastDayAhead(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    scheduled_generation = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'generation_forecast_day_ahead'


class GenerationForecastWindsolar(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    solar_dayahead = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    solar_intraday = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    wind_dayahead = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    wind_intraday = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'generation_forecast_windsolar'


class HydroReservoirStorage(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    stored_energy = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'hydro_reservoir_storage'


class Ipto1DayAheadLoadForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    load_forecast = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_1day_ahead_load_forecast'


class Ipto1DayAheadResForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    res_forecast = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_1day_ahead_res_forecast'


class Ipto2DayAheadLoadForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    load_forecast = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_2day_ahead_load_forecast'


class Ipto2DayAheadResForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    res_forecast = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_2day_ahead_res_forecast'


class Ipto3IntradayLoadForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    load_forecast = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_3intraday_load_forecast'


class Ipto3IntradayResForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    res_forecast = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_3intraday_res_forecast'


class IptoDailyEnergyBalance(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    lignite = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    natural_gas = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    hydroelectric = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    renewables = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    net_imports = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_daily_energy_balance'


class IptoNetInterconnectionFlows(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    albania = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    fyrom = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    bulgaria = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    turkey = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    italy = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_net_interconnection_flows'


class IptoResInjections(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    res_injections = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_res_injections'


class IptoUnitProduction(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    point_id = models.TextField(blank=True, null=True)
    value = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_unit_production_and_system_facts'


class IptoWeekAheadLoadForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    target_timestamp = models.DateTimeField()
    load_forecast = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'ipto_week_ahead_load_forecast'
        unique_together = (('timestamp', 'target_timestamp'),)


class TotalLoadActual(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    actual_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'total_load_actual'


class TotalLoadDayAhead(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'total_load_day_ahead'


class TotalLoadMonthAhead(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    min_total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    max_total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'total_load_month_ahead'


class TotalLoadWeekAhead(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    min_total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    max_total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'total_load_week_ahead'


class TotalLoadYearAhead(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    min_total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    max_total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'total_load_year_ahead'

class Openmeteo(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    temperature_2m_avg = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    windspeed_10m_avg = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    relativehumidity_2m_avg = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    direct_radiation_avg = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)
    diffuse_radiation_avg = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'openmeteo'

class DayAheadTotalLoadForecast(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    total_load = models.DecimalField(max_digits=20, decimal_places=10, blank=True, null=True)

    class Meta:
        managed = False
        db_table = "day_ahead_total_load_forecast"

class N1DayAheadClassification(models.Model):
    timestamp = models.DateTimeField(primary_key=True)
    label = models.CharField(max_length=10)
    p_insecure = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True) # Probability that the hour is insecure
    class Meta:
        managed = False
        db_table = "n1_day_ahead_classification"