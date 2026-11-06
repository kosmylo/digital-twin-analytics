import logging
import json
import pandas as pd
from django.utils.timezone import make_aware
from django.http import JsonResponse
from rest_framework.response import Response
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from datetime import datetime, timezone
from .models import ActualGenerationPerType, TotalLoadActual
from data_analytics.hourly import hour_record
import pandapower as pp
from .utils import map_loads, map_generators, extract_results
from card_feed.models import SimulationNotification

logger = logging.getLogger(__name__)

# Network artifacts. Defaults point at the bundled 35-bus model. Point these
# at your own pandapower JSON and metadata CSVs to run a different network.
from core.utils import get_config
from core.utils import resource_path
NETWORK_MODEL_PATH = resource_path(get_config('NETWORK_MODEL_PATH', 'data/digital_twin_ext_grid.json'))
NETWORK_BUSES_CSV = resource_path(get_config('NETWORK_BUSES_CSV', 'data/buses.csv'))
NETWORK_LINES_CSV = resource_path(get_config('NETWORK_LINES_CSV', 'data/lines.csv'))

# Load CSV data
buses_metadata = pd.read_csv(NETWORK_BUSES_CSV)
lines_metadata = pd.read_csv(NETWORK_LINES_CSV)

# Create sequential mapping for buses and lines
bus_name_to_index = {str(name): idx for idx, name in enumerate(buses_metadata['name'].astype(str))}
line_name_to_index = {str(name): idx for idx, name in enumerate(lines_metadata['name'].astype(str))}

def read_request_datetime(body, request):
    """Timestamp of a simulation request: the validated JSON body first (the
    gateway's contract for every tool argument), then the query string (the
    dashboard's legacy placement)."""
    value = (body or {}).get('datetime') if isinstance(body, dict) else None
    if value:
        return str(value)
    getter = getattr(getattr(request, 'GET', None), 'get', None)
    return getter('datetime') if getter else None


def bus_geodata_by_id(pp_net):
    """(bus_id, geodata_row) pairs joined by bus identity. Geodata rows whose
    index is not a bus are skipped and reported; buses without geodata are
    reported and omitted, so an adopter sees exactly which elements lack
    coordinates instead of receiving silently shifted ones."""
    bus_ids = set(int(i) for i in pp_net.bus.index)
    seen = set()
    for gid, row in pp_net.bus_geodata.iterrows():
        try:
            bid = int(gid)
        except (TypeError, ValueError):
            logger.warning('bus_geodata index %r is not a bus id; skipped', gid)
            continue
        if bid not in bus_ids:
            logger.warning('bus_geodata row %s has no matching bus; skipped', bid)
            continue
        seen.add(bid)
        yield bid, row
    missing = sorted(bus_ids - seen)
    if missing:
        logger.warning('%d bus(es) without geodata omitted from the topology: %s', len(missing), missing[:20])


def generation_totals_from_record(record):
    """Measured generation per energy category at one instant, taken from every
    numeric field of the measurement record (the columns of
    actual_generation_per_type). Adding a category to the measurement table and
    its model makes it available here without editing this function; the
    category name must match the energy_category label of the network's
    generators. A missing or non-finite value is kept as None, never converted
    to zero, so that the mapper reports it as a missing measurement."""
    import math
    totals = {}
    for f in record._meta.fields:
        if f.name == 'timestamp' or f.get_internal_type() not in ('DecimalField', 'FloatField', 'IntegerField', 'BigIntegerField'):
            continue
        v = getattr(record, f.name)
        try:
            fv = float(v) if v is not None else None
        except (TypeError, ValueError):
            fv = None
        totals[f.name] = fv if (fv is not None and math.isfinite(fv)) else None
    return totals

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def network_topology(request):
    """
    Returns the network topology with additional metadata
    """
    try:
        # Load the pandapower network (adjust path as needed)
        pp_net = pp.from_json(NETWORK_MODEL_PATH)

        # Check if geodata is available
        if 'bus_geodata' not in pp_net or pp_net.bus_geodata.empty:
            raise ValueError("No geodata available for the buses.")

        # Initialize topology data
        topology = {
            'buses': {},  # bus_id: (x, y)
            'lines': {}   # line_id: (bus_id1, bus_id2)
        }

        metadata = {
            'buses': {},  # bus_id: metadata
            'lines': {}   # line_id: metadata
        }

        # Coordinates are joined to buses by bus identity, never by row position:
        # a differently ordered or sparse geodata index must not change which
        # bus a coordinate belongs to. Buses without geodata are reported.
        for bus_id, geodata_row in bus_geodata_by_id(pp_net):
            bus_name = pp_net.bus.loc[bus_id, 'name']  # Get the name of the bus
            
            if bus_name == 'Slack':
                continue  # Skip the Slack bus
            
            topology['buses'][int(bus_id)] = (geodata_row['x'], geodata_row['y'])

            # Ensure correct mapping from buses.csv
            if bus_name in bus_name_to_index:
                bus_meta_idx = bus_name_to_index[bus_name]
                bus_meta = buses_metadata.iloc[bus_meta_idx]

                metadata['buses'][int(bus_id)] = {
                    'voltage_nominal': float(bus_meta['v_nom']) if pd.notna(bus_meta['v_nom']) else None,
                    'type': bus_meta['symbol'] if pd.notna(bus_meta['symbol']) else "Unknown",
                    'country': bus_meta['country'] if pd.notna(bus_meta['country']) else None
                }
            else:
                metadata['buses'][int(bus_id)] = {
                    'voltage_nominal': None,
                    'type': "Unknown",
                    'country': None
                }

        # Extract line connections (from 'from_bus' and 'to_bus')
        for idx, line in pp_net.line.iterrows():
            line_name = line.get('name', '')  # Get the name of the line (if available)
            
            if line_name == 'Slack-to-Bus':
                continue  # Skip the Slack-to-Bus line
        
            bus_id1 = int(line['from_bus'])
            bus_id2 = int(line['to_bus'])
            topology['lines'][idx] = (bus_id1, bus_id2)

            # Ensure correct mapping from lines.csv
            if line_name in line_name_to_index:
                line_meta_idx = line_name_to_index[line_name]
                line_meta = lines_metadata.iloc[line_meta_idx]

                metadata['lines'][idx] = {
                    'voltage_nominal': float(line_meta['v_nom']) if pd.notna(line_meta['v_nom']) else None,
                    'length_km': float(line_meta['length']) if pd.notna(line_meta['length']) else None,
                    'carrier': line_meta['carrier'] if pd.notna(line_meta['carrier']) else "Unknown",
                    'underground': bool(line_meta['underground']) if pd.notna(line_meta['underground']) else None
                }
            else:
                metadata['lines'][idx] = {
                    'voltage_nominal': None,
                    'length_km': None,
                    'carrier': "Unknown",
                    'underground': None
                }

        # Return the response with the original structure and added metadata
        return Response({
            "topology": topology,
            "metadata": metadata
        })
    
    except ValueError as ve:
        # Handle missing geodata or other value-related issues
        return Response({'error': str(ve)}, status=400)
    
    except Exception as e:
        # Handle any other unforeseen errors
        return Response({'error': 'An error occurred while processing the network topology: ' + str(e)}, status=500)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def simulate_scenario_hour(request):
    """
    Scenario simulation for a specific date and time for the DT
    """
    datetime_str = request.GET.get('datetime')
    if not datetime_str:
        return Response({'error': 'Datetime parameter is required.'}, status=400)
    # Notification persistence is a state change. The dashboard keeps the
    # default (true); the agent gateway always passes persist_notifications=false
    # so the snapshot simulation tool is read-only when invoked by the assistant
    # (R4: no side effect without approval).
    persist = str(request.GET.get('persist_notifications', 'true')).strip().lower() not in ('0', 'false', 'no')
    
    # Parse datetime: accept ISO8601 with timezone (e.g. 2025-12-26T03:00:00+00:00 or Z),
    # plus legacy formats "YYYY-MM-DD HH:MM:SS" and "YYYY-MM-DDTHH:MM:SS".
    timestamp = None
    s = (datetime_str or "").strip()
    if s.endswith("Z"):
        s = s.replace("Z", "+00:00")
 
    # 1) ISO8601 parse (handles timezone offsets like +00:00)
    try:
        timestamp = datetime.fromisoformat(s)
    except ValueError:
        timestamp = None
 
    # 2) Fallback to legacy formats (no timezone)
    if timestamp is None:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                timestamp = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
 
    if timestamp is None:
        return Response(
            {"error": "Invalid datetime format. Use ISO8601 (e.g. 2025-12-26T03:00:00+00:00) or 'YYYY-MM-DD HH:MM:SS'."},
            status=400,
        )
 
    # Normalize to UTC-aware datetime for DB comparisons
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    else:
        timestamp = timestamp.astimezone(timezone.utc)
    
    # Hourly means of the requested hour: identical to the single sample of an
    # hourly series, the mean of the quarters of a quarter-hourly one.
    gen_data = hour_record(ActualGenerationPerType, timestamp)
    load_record = hour_record(TotalLoadActual, timestamp)

    # Load the pandapower network
    pp_net = pp.from_json(NETWORK_MODEL_PATH)

    # Map loads
    if load_record is not None and load_record.actual_load is not None:
        total_load_value = float(load_record.actual_load)
        map_loads(pp_net, total_load_value)
    else:
        return Response({'error': 'No load data available for the specified timestamp.'}, status=400)
    
    # Map generators
    if gen_data is not None:
        generation_totals = generation_totals_from_record(gen_data)
        mapping_report = map_generators(pp_net, generation_totals)
    else:
        return Response({'error': 'No generation data available for the specified timestamp.'}, status=400)
    
    # Run power flow simulation
    try:
        pp.runpp(pp_net)
        if pp_net['converged']:
            # Prepare results
            results = extract_results(pp_net)
            results['mapping_report'] = mapping_report
            results['solver'] = {'algorithm': 'newton_raphson', 'converged': bool(pp_net['converged'])}

            # Initialize notification counts
            voltage_issues_count = 0
            loading_issues_count = 0

            # Check for voltage and loading issues
            bus_voltages = results.get("bus_voltages", {})
            line_loadings = results.get("line_loadings", {})

            for bus_id, voltage_info in bus_voltages.items():
                vm_pu = voltage_info.get("vm_pu")
                if vm_pu > 1.1 or vm_pu < 0.9:
                    message = f"Bus {bus_id}: Voltage {vm_pu} out of range."
                    # Determine priority
                    if vm_pu > 1.2 or vm_pu < 0.8:
                        priority = 'high'
                    else:
                        priority = 'medium'
                    # Count the violation regardless of persistence
                    voltage_issues_count += 1
                    if persist:
                        # Create notification if it doesn't already exist
                        SimulationNotification.objects.get_or_create(
                            message=message,
                            simulation_timestamp=timestamp,
                            defaults={'priority': priority}
                        )

            for line_id, loading_info in line_loadings.items():
                loading_percent = loading_info.get("loading_percent")
                if loading_percent > 100:
                    message = f"Line {line_id}: Loading {loading_percent}% exceeds limit."
                    # Determine priority
                    if loading_percent > 120:
                        priority = 'high'
                    else:
                        priority = 'medium'
                    # Count the violation regardless of persistence
                    loading_issues_count += 1
                    if persist:
                        # Create notification if it doesn't already exist
                        SimulationNotification.objects.get_or_create(
                            message=message,
                            simulation_timestamp=timestamp,
                            defaults={'priority': priority}
                        )

            return Response(results)
        else:
            return Response({'error': 'Power flow did not converge.'}, status=500)
    except Exception as e:
        return Response({'error': str(e)}, status=500)
    
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def simulate_with_line_outages(request):
    """
    Simulate the scenario with specified lines out of service.
    """
    try:
        # Parse the request body
        data = json.loads(request.body)

        if 'out_of_service_lines' not in data:
            return JsonResponse({'error': 'Invalid input format. Must contain "out_of_service_lines".'}, status=400)

        out_of_service_lines = data['out_of_service_lines']  # List of line indices to disable

        # Load the base pandapower network
        pp_net = pp.from_json(NETWORK_MODEL_PATH)

        # Disable the specified lines
        pp_net.line.loc[out_of_service_lines, 'in_service'] = False

        # Timestamp contract: the gateway sends every tool argument in the JSON
        # body; the query string is kept only as a fallback for the dashboard.
        datetime_str = read_request_datetime(data, request)
        if not datetime_str:
            return JsonResponse({'error': 'Datetime parameter is required.'}, status=400)

        # Parse datetime: accept ISO8601 with timezone (e.g. 2025-12-26T03:00:00+00:00 or Z),
        # plus legacy formats "YYYY-MM-DD HH:MM:SS" and "YYYY-MM-DDTHH:MM:SS".
        timestamp = None
        s = (datetime_str or "").strip()
        if s.endswith("Z"):
            s = s.replace("Z", "+00:00")
    
        # 1) ISO8601 parse (handles timezone offsets like +00:00)
        try:
            timestamp = datetime.fromisoformat(s)
        except ValueError:
            timestamp = None
    
        # 2) Fallback to legacy formats (no timezone)
        if timestamp is None:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    timestamp = datetime.strptime(s, fmt)
                    break
                except ValueError:
                    continue
    
        if timestamp is None:
            return Response(
                {"error": "Invalid datetime format. Use ISO8601 (e.g. 2025-12-26T03:00:00+00:00) or 'YYYY-MM-DD HH:MM:SS'."},
                status=400,
            )
    
        # Normalize to UTC-aware datetime for DB comparisons
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        else:
            timestamp = timestamp.astimezone(timezone.utc)

        # Hourly means of the requested hour (see the snapshot endpoint).
        gen_data = hour_record(ActualGenerationPerType, timestamp)
        load_record = hour_record(TotalLoadActual, timestamp)

        # Map loads
        if load_record is not None and load_record.actual_load is not None:
            total_load_value = float(load_record.actual_load)
            map_loads(pp_net, total_load_value)
        else:
            return JsonResponse({'error': 'No load data available for the specified timestamp.'}, status=400)

        # Map generators
        if gen_data is not None:
            generation_totals = generation_totals_from_record(gen_data)
            mapping_report = map_generators(pp_net, generation_totals)
        else:
            return JsonResponse({'error': 'No generation data available for the specified timestamp.'}, status=400)

        # Run power flow simulation
        try:
            pp.runpp(pp_net)
            if pp_net['converged']:
                results = extract_results(pp_net)
                results['mapping_report'] = mapping_report
                results['solver'] = {'algorithm': 'newton_raphson', 'converged': bool(pp_net['converged'])}

                voltage_issues_count = 0
                loading_issues_count = 0

                bus_voltages = results.get("bus_voltages", {})
                line_loadings = results.get("line_loadings", {})

                # Voltage checks
                for bus_id, voltage_info in bus_voltages.items():
                    vm_pu = voltage_info.get("vm_pu")
                    if vm_pu > 1.1 or vm_pu < 0.9:
                        message = f"Bus {bus_id}: Voltage {vm_pu} out of range."
                        priority = 'high' if (vm_pu > 1.2 or vm_pu < 0.8) else 'medium'
                        notification, created = SimulationNotification.objects.get_or_create(
                            message=message,
                            simulation_timestamp=timestamp,
                            defaults={'priority': priority}
                        )
                        if created:
                            voltage_issues_count += 1

                # Line loading checks
                for line_id, loading_info in line_loadings.items():
                    loading_percent = loading_info.get("loading_percent")
                    if loading_percent > 100:
                        message = f"Line {line_id}: Loading {loading_percent}% exceeds limit."
                        priority = 'high' if loading_percent > 120 else 'medium'
                        notification, created = SimulationNotification.objects.get_or_create(
                            message=message,
                            simulation_timestamp=timestamp,
                            defaults={'priority': priority}
                        )
                        if created:
                            loading_issues_count += 1

                return JsonResponse(results)
            else:
                return JsonResponse({'error': 'Power flow did not converge.'}, status=500)
        except Exception as e:
            return JsonResponse({'error': str(e)}, status=500)

    except Exception as e:
        logger.error(f"Error in simulate_with_line_outages: {e}")
        return JsonResponse({'error': f"An error occurred: {str(e)}"}, status=500)