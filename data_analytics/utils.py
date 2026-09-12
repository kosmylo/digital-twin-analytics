def convert_to_camel_case(snake_str):
    """Converts snake_case to CamelCase for matching Django model names."""
    components = snake_str.split('_')
    return ''.join(x.title() for x in components)