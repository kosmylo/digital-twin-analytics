"""JSON schemas of the tools' arguments, derived from their DRF serializers.

The same schemas reach the model in every prompt (tools.prompt_tools) and the
exported file prompts/tool_schemas.json, so the model sees exactly the
contract that schema validation enforces.
"""

from typing import Any, Dict, Optional

from rest_framework import serializers as drf

FIELD_MAP = {
    drf.CharField: {"type": "string"},
    drf.IntegerField: {"type": "integer"},
    drf.DateTimeField: {"type": "string", "format": "date-time"},
    drf.DateField: {"type": "string", "format": "date", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
    drf.BooleanField: {"type": "boolean"},
    drf.FloatField: {"type": "number"},
}


def field_to_schema(field) -> Dict[str, Any]:
    if isinstance(field, drf.ListField):
        out = {"type": "array", "items": field_to_schema(field.child)}
        if not field.allow_empty:
            out["minItems"] = 1
        if field.help_text:
            out["description"] = str(field.help_text)
        return out
    if isinstance(field, drf.ChoiceField):
        return {"type": "string", "enum": [str(c) for c in field.choices]}
    for cls, schema in FIELD_MAP.items():
        if isinstance(field, cls):
            out = dict(schema)
            if isinstance(field, drf.IntegerField) and field.min_value is not None:
                out["minimum"] = field.min_value
            if field.help_text:
                out["description"] = str(field.help_text)
            return out
    return {"type": "string", "description": f"unmapped field type {type(field).__name__}"}


def serializer_to_schema(ser_cls) -> Optional[Dict[str, Any]]:
    if ser_cls is None:
        return None
    ser = ser_cls()
    props, required = {}, []
    for name, field in ser.fields.items():
        props[name] = field_to_schema(field)
        if field.required:
            required.append(name)
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}
