"""Encrypted columns are write-only: no API response ever carries them (P0-S1).

The column names come from the ORM metadata (every ``EncryptedString`` column),
so a new encrypted column (e.g. per-org ServiceNow credentials) is covered
automatically. Request bodies may accept these fields; responses never return them.
"""

from __future__ import annotations

from typing import Any

from api.main import _STREAM_FIELDS, app
from api.models import Base
from core.db_types import encrypted_columns


def _secret_names() -> set[str]:
    """Return the names of all encrypted columns in the ORM metadata."""
    return {c.name for c in encrypted_columns(Base.metadata)}


def _resolve(schema: dict[str, Any], components: dict[str, Any]) -> dict[str, Any]:
    """Follow a ``$ref`` to its component schema."""
    ref = schema.get("$ref")
    if ref:
        return components[ref.rsplit("/", 1)[-1]]
    return schema


def _property_names(
    schema: dict[str, Any], components: dict[str, Any], seen: set[str]
) -> set[str]:
    """Collect every property name reachable from ``schema`` (nested, unions, arrays)."""
    ref = schema.get("$ref")
    if ref:
        if ref in seen:
            return set()
        seen.add(ref)
    schema = _resolve(schema, components)
    names: set[str] = set(schema.get("properties", {}))
    children: list[dict[str, Any]] = list(schema.get("properties", {}).values())
    for key in ("items", "additionalProperties"):
        if isinstance(schema.get(key), dict):
            children.append(schema[key])
    for key in ("anyOf", "oneOf", "allOf"):
        children.extend(schema.get(key, []))
    for child in children:
        names |= _property_names(child, components, seen)
    return names


def _response_property_names() -> set[str]:
    """Return every property name in every response schema of the OpenAPI spec."""
    spec = app.openapi()
    components = spec.get("components", {}).get("schemas", {})
    names: set[str] = set()
    for path_item in spec["paths"].values():
        for operation in path_item.values():
            for response in operation.get("responses", {}).values():
                for media in response.get("content", {}).values():
                    names |= _property_names(media.get("schema", {}), components, set())
    return names


def test_known_secret_columns_are_encrypted() -> None:
    """The guard below only works if the secret columns are marked encrypted."""
    assert {"smtp_user", "smtp_pass", "slack_webhook_url"} <= _secret_names()


def test_response_schemas_have_properties() -> None:
    """Sanity check: the walker actually finds response fields."""
    assert {"ticket_id", "status"} <= _response_property_names()


def test_no_response_schema_returns_an_encrypted_column() -> None:
    """No REST response model exposes an encrypted column."""
    leaked = _secret_names() & _response_property_names()
    assert leaked == set(), f"encrypted columns exposed in API responses: {leaked}"


def test_websocket_stream_never_sends_an_encrypted_column() -> None:
    """The WebSocket per-node stream allow-list excludes encrypted columns."""
    assert _secret_names() & set(_STREAM_FIELDS) == set()
