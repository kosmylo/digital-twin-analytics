import logging
from rest_framework.response import Response
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from django.apps import apps
from datetime import datetime
from .utils import convert_to_camel_case
from django.utils.timezone import make_aware
from pytz import timezone

logger = logging.getLogger(__name__)


def model_for_table(table_name: str):
    """The data_analytics model whose Meta.db_table equals table_name; falls
    back to a model class named like the CamelCase form of the table name."""
    for model in apps.get_app_config('data_analytics').get_models():
        if model._meta.db_table == table_name:
            return model
    return apps.get_model('data_analytics', convert_to_camel_case(table_name))

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_tables_and_variables(request):
    """
    Retrieve tables and their variables for the dropdown menu.
    """
    metadata = {}
    try:
        logger.info("Fetching tables and variables for dropdown menus.")
        # Specify your app name here to only include models from this app
        app_models = apps.get_app_config('data_analytics').get_models()  
        for model in app_models:
            fields = []
            # Handle the special case for ipto_week_ahead_load_forecast
            if model._meta.db_table == 'ipto_week_ahead_load_forecast':
                fields = ['load_forecast']
            else:
                for field in model._meta.get_fields():
                    # Exclude 'timestamp' and 'value' fields
                    if field.name == 'timestamp' or field.name == 'value':
                        continue
                    elif field.name == 'point_id':
                        # Include distinct 'point_id' values directly in the fields list
                        point_ids = model.objects.values_list('point_id', flat=True).distinct()
                        fields.extend(list(point_ids))  # Add distinct point_id values directly to fields
                    else:
                        fields.append(field.name)
            if fields:
                metadata[model._meta.db_table] = fields
        logger.info(f"Successfully fetched metadata: {metadata}")
        return Response(metadata, status=200)
    except Exception as e:
        logger.error(f"Error fetching tables and variables: {e}")
        return Response({"error": str(e)}, status=500)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def data_retrieval(request):
    """
    Retrieve data from a specific table and variable based on a timestamp or range.
    """
    table_name = request.query_params.get('table')
    variable = request.query_params.get('variable')
    start_date_str = request.query_params.get('start_date')
    end_date_str = request.query_params.get('end_date')

    if not table_name or not variable or not start_date_str:
        logger.error("Table, variable, and start_date parameters are required.")
        return Response({"error": "Table, variable, and start_date parameters are required."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d')
        start_date = start_date.replace(hour=0, minute=0, second=0, microsecond=0)  # Set start_date to start of the day

        # If no end_date is provided, set it to the end of the start_date (23:59 of the same day)
        if not end_date_str:
            end_date = start_date.replace(hour=23, minute=59, second=59, microsecond=999999)
        else:
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d')
            end_date = end_date.replace(hour=23, minute=59, second=59, microsecond=999999)  # Set end_date to end of the day

        # Make dates timezone-aware
        local_tz = timezone('UTC') 
        start_date = make_aware(start_date, local_tz)
        if end_date:
            end_date = make_aware(end_date, local_tz)

    except ValueError:
        logger.error(f"Invalid date format provided: {start_date_str} or {end_date_str}")
        return Response({"error": "Invalid date format. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        # Resolve the model by its declared database table, so any model of the
        # data_analytics app with db_table == table_name is retrievable whatever
        # its class name (the CamelCase name is accepted as a fallback).
        model = model_for_table(table_name)
        logger.info(f"Fetching data from table: {table_name} ({model.__name__}), variable: {variable}, start_date: {start_date}, end_date: {end_date}")

        if table_name == 'ipto_week_ahead_load_forecast':
            logger.info("Handling special case for ipto_week_ahead_load_forecast.")
            variable = 'load_forecast'  # Ensure the variable is set correctly for this table

            # Filter by the given timestamp and retrieve target_timestamp and load_forecast
            if end_date:
                model_data = model.objects.filter(timestamp__range=(start_date, end_date))
            else:
                model_data = model.objects.filter(timestamp=start_date)

            if not model_data.exists():
                logger.warning(f"No data found for timestamp: {start_date}, in the given date range.")
                return Response({"message": f"No data found for the selected date."}, status=status.HTTP_404_NOT_FOUND)

            # Return only target_timestamp renamed as timestamp and load_forecast
            values = model_data.values('target_timestamp', 'load_forecast')
            for entry in values:
                entry['timestamp'] = entry.pop('target_timestamp')
        else:
            # Check if 'point_id' exists in the model, meaning the variable is a point_id
            if 'point_id' in [field.name for field in model._meta.get_fields()]:
                logger.info(f"Table {model_name} contains point_id. Fetching data for point_id: {variable}.")
                # Filter data based on point_id and the date range
                if end_date:
                    model_data = model.objects.filter(point_id=variable, timestamp__range=(start_date, end_date))
                else:
                    model_data = model.objects.filter(point_id=variable, timestamp=start_date)

                # Check if data exists
                if not model_data.exists():
                    logger.warning(f"No data found for point_id: {variable}, in the given date range.")
                    return Response({"message": f"No data found for point_id: {variable}."}, status=status.HTTP_404_NOT_FOUND)

                # Return the timestamp and the value field for this point_id
                values = model_data.values('timestamp', 'value')
            else:
                # If there is no 'point_id', treat the variable as a column name to retrieve
                if not hasattr(model, variable):
                    logger.error(f"Variable {variable} not found in table {table_name}.")
                    return Response({"error": f"Variable {variable} not found in table {table_name}."}, status=status.HTTP_400_BAD_REQUEST)

                logger.info(f"Fetching data for variable: {variable}.")
                
                # Filter by timestamp and retrieve the requested variable
                if end_date:
                    model_data = model.objects.filter(timestamp__range=(start_date, end_date))
                else:
                    model_data = model.objects.filter(timestamp=start_date)

                # Check if data exists
                if not model_data.exists():
                    logger.warning(f"No data found for variable: {variable}, in the given date range.")
                    return Response({"message": f"No data found for variable: {variable}."}, status=status.HTTP_404_NOT_FOUND)

                # Select only the requested variable and timestamp
                values = model_data.values('timestamp', variable)

        logger.info(f"Data retrieval successful for {model_name}.")

        # Convert timestamps in the response to timezone-aware format if necessary
        for entry in values:
            if entry['timestamp'].tzinfo is None:  # Check if the timestamp is naive
                entry['timestamp'] = make_aware(entry['timestamp'], local_tz).isoformat()

        # Define labels
        figure_label = f"{table_name}"
        x_axis_label = "timestamp"
        
        # One data contract for every variable: canonical unit (used by the
        # governance layer's renderer and by the offline evaluator) and the
        # display label of the dashboard axis, derived from the same table.
        unit_by_variable = {
            "temperature_2m_avg": "degC", "windspeed_10m_avg": "m/s", "relativehumidity_2m_avg": "%",
            "direct_radiation_avg": "W/m2", "diffuse_radiation_avg": "W/m2", "price": "EUR/MWh",
            "stored_energy": "MWh",
        }
        label_unit = {"degC": "Celsius", "EUR/MWh": "Euros/MWh"}
        unit = unit_by_variable.get(variable, "MW")
        y_axis_label = f"{variable} ({label_unit.get(unit, unit)})"
        response_data = {
            "figure_label": figure_label,
            "x_axis_label": x_axis_label,
            "y_axis_label": y_axis_label,
            "unit": unit,
            "variable": variable,
            "data": list(values)
        }

        return Response(response_data, status=status.HTTP_200_OK)

    except LookupError:
        logger.error(f"Table {table_name} not found.")
        return Response({"error": f"Table {table_name} not found."}, status=status.HTTP_400_BAD_REQUEST)
    
    except Exception as e:
        logger.error(f"An error occurred: {str(e)}")
        return Response({"error": f"An error occurred: {str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
