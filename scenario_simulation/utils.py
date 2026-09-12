import logging

logger = logging.getLogger(__name__)

ENERGY_CATEGORY_COLUMN = "energy_category"


def classify_generators(pp_net):
    """
    Assign an energy-source category to every generator element in a dedicated
    'energy_category' column. pandapower's own 'type' column is electrical
    connection metadata (wye/delta) and is never read as an energy category.
    An existing, non-empty energy_category value is respected; rows without one
    are classified from the element name. Names matching no known pattern are
    categorized 'unknown' and reported so that an adopter can supply an explicit
    mapping (see the README integration guide).
    """
    def get_gen_type(name):
        name_lower = str(name).lower()
        if 'solar' in name_lower:
            return 'solar'
        elif 'onwind' in name_lower or 'wind_onshore' in name_lower or 'offwind' in name_lower:
            return 'wind_onshore'
        elif 'lignite' in name_lower or 'brown_coal' in name_lower or 'coal' in name_lower:
            return 'fossil_brown_coal_lignite'
        elif 'ocgt' in name_lower or 'ccgt' in name_lower or 'gas' in name_lower:
            return 'fossil_gas'
        elif 'oil' in name_lower:
            return 'fossil_oil'
        elif 'hydro' in name_lower:
            if 'pumped_storage' in name_lower:
                return 'hydro_pumped_storage'
            return 'hydro_water_reservoir'
        elif 'biomass' in name_lower:
            return 'biomass'
        elif 'geothermal' in name_lower:
            return 'geothermal'
        elif 'nuclear' in name_lower:
            return 'nuclear'
        logger.warning(f"Unknown generator type for generator '{name}'.")
        return 'unknown'

    for table in ['sgen', 'gen']:
        if hasattr(pp_net, table) and len(pp_net[table]) > 0:
            df = pp_net[table]
            if ENERGY_CATEGORY_COLUMN not in df.columns:
                df[ENERGY_CATEGORY_COLUMN] = None
            existing = df[ENERGY_CATEGORY_COLUMN].astype(object)
            blank = existing.isna() | (existing.astype(str).str.strip() == '') | (existing.astype(str) == 'None')
            df.loc[blank, ENERGY_CATEGORY_COLUMN] = df.loc[blank, 'name'].apply(get_gen_type)


def map_loads(pp_net, total_load_value):
    """
    Distribute the total load value equally among all loads in the pandapower
    network. Equal allocation and the template's reactive powers are a stated
    modeling assumption of this reference adapter; adopters replace them with a
    load-participation mapping for their own system.
    """
    num_loads = len(pp_net.load)
    if num_loads == 0:
        logger.warning('No loads found in the pandapower network.')
        return
    load_per_bus = total_load_value / num_loads
    pp_net.load['p_mw'] = load_per_bus
    logger.info(f'Distributed total load of {total_load_value} MW equally among {num_loads} loads.')


def map_generators(pp_net, generation_totals):
    """
    Assign each measured generation category total to the network. A category's
    aggregate is allocated once, shared equally across the eligible elements of
    both element tables (gen and sgen) together, so that totals are conserved.
    A measured zero assigns zero. Categories without any eligible element, and
    elements of unknown type, are reported and returned so the caller can flag
    the mapping. Returns {"unmapped_categories": [...], "unknown_elements": n}.
    """
    classify_generators(pp_net)
    report = {"unmapped_categories": [], "unknown_elements": 0, "missing_measurements": []}
    for table in ['sgen', 'gen']:
        if hasattr(pp_net, table) and len(pp_net[table]) > 0 and ENERGY_CATEGORY_COLUMN in pp_net[table].columns:
            report["unknown_elements"] += int((pp_net[table][ENERGY_CATEGORY_COLUMN] == 'unknown').sum())
    for gen_type, total_p_mw in (generation_totals or {}).items():
        if total_p_mw is None:
            # Missing measurement: the template dispatch of that category is kept
            # unchanged and the category is reported, so the operating point is
            # marked incomplete rather than treated as measured.
            report["missing_measurements"].append(gen_type)
            continue
        total_p_mw = float(total_p_mw)
        targets = []
        for table in ['sgen', 'gen']:
            if hasattr(pp_net, table) and len(pp_net[table]) > 0 and ENERGY_CATEGORY_COLUMN in pp_net[table].columns:
                for idx in pp_net[table][pp_net[table][ENERGY_CATEGORY_COLUMN] == gen_type].index:
                    targets.append((table, idx))
        if not targets:
            if total_p_mw != 0.0:
                logger.warning(f"No generators found for type '{gen_type}' in gen or sgen; {total_p_mw} MW unmapped.")
                report["unmapped_categories"].append(gen_type)
            continue
        per_element = total_p_mw / len(targets)   # allocated once across both tables
        for table in {t for t, _ in targets}:
            if str(pp_net[table]['p_mw'].dtype) != 'float64':
                pp_net[table]['p_mw'] = pp_net[table]['p_mw'].astype(float)   # integer-valued templates
        for table, idx in targets:
            pp_net[table].at[idx, 'p_mw'] = per_element
        logger.info(f"Assigned {total_p_mw} MW of '{gen_type}' across {len(targets)} elements (gen and sgen).")
    return report


def extract_results(pp_net):
    """
    Extract results from the pandapower network after simulation.
    """

    # Exclude Slack bus from bus results
    slack_bus_index = pp_net.bus[pp_net.bus['name'] == 'Slack'].index
    bus_voltages = pp_net.res_bus[~pp_net.res_bus.index.isin(slack_bus_index)]

    # Exclude Slack-to-Bus line from line results
    slack_line_index = pp_net.line[pp_net.line['name'] == 'Slack-to-Bus'].index
    line_loadings = pp_net.res_line[~pp_net.res_line.index.isin(slack_line_index)]

    # Initialize dictionaries for aggregated generator and load power
    generator_power = {}
    load_power = {}

    # Aggregate static generators (sgen) per bus
    for idx, row in pp_net.res_sgen.iterrows():
        bus_id = int(pp_net.sgen.loc[idx, 'bus'])
        if bus_id not in generator_power:
            generator_power[bus_id] = {'p_mw': 0.0, 'q_mvar': 0.0}
        generator_power[bus_id]['p_mw'] += row['p_mw']
        generator_power[bus_id]['q_mvar'] += row['q_mvar']

    # Aggregate dispatchable generators (gen) per bus
    for idx, row in pp_net.res_gen.iterrows():
        bus_id = int(pp_net.gen.loc[idx, 'bus'])
        if bus_id not in generator_power:
            generator_power[bus_id] = {'p_mw': 0.0, 'q_mvar': 0.0}
        generator_power[bus_id]['p_mw'] += row['p_mw']
        generator_power[bus_id]['q_mvar'] += row['q_mvar']

    # Aggregate loads per bus
    for idx, row in pp_net.res_load.iterrows():
        bus_id = int(pp_net.load.loc[idx, 'bus'])
        if bus_id not in load_power:
            load_power[bus_id] = {'p_mw': 0.0, 'q_mvar': 0.0}
        load_power[bus_id]['p_mw'] += row['p_mw']
        load_power[bus_id]['q_mvar'] += row['q_mvar']

    # Assessment contract: which elements the scenario expected to assess, which
    # were deliberately out of service, and the network's stored voltage limits,
    # so that a summary can state how many expected elements were actually
    # assessed and against which limits, instead of counting only finite rows.
    bus_tbl = pp_net.bus[~pp_net.bus.index.isin(slack_bus_index)]
    line_tbl = pp_net.line[~pp_net.line.index.isin(slack_line_index)]
    in_service_b = bus_tbl['in_service'].astype(bool) if 'in_service' in bus_tbl.columns else bus_tbl.index.map(lambda _: True)
    in_service_l = line_tbl['in_service'].astype(bool) if 'in_service' in line_tbl.columns else line_tbl.index.map(lambda _: True)
    assessment = {
        'expected_buses': [int(i) for i in bus_tbl.index[list(in_service_b)]],
        'expected_lines': [int(i) for i in line_tbl.index[list(in_service_l)]],
        'out_of_service_lines': [int(i) for i in line_tbl.index[[not x for x in in_service_l]]],
        'out_of_service_buses': [int(i) for i in bus_tbl.index[[not x for x in in_service_b]]],
    }
    bus_limits = None
    if 'min_vm_pu' in bus_tbl.columns and 'max_vm_pu' in bus_tbl.columns:
        bus_limits = {int(i): {'min_vm_pu': float(r['min_vm_pu']), 'max_vm_pu': float(r['max_vm_pu'])}
                      for i, r in bus_tbl[['min_vm_pu', 'max_vm_pu']].iterrows()}

    results = {
        'bus_voltages': bus_voltages[['vm_pu', 'va_degree']].to_dict(orient='index'),
        'line_loadings': line_loadings[['loading_percent']].to_dict(orient='index'),
        'generator_power': generator_power,
        'load_power': load_power,
        'assessment': assessment,
        'bus_limits': bus_limits
    }
    return results