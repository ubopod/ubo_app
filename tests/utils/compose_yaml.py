"""Strict YAML loading for rendered compose files."""

from __future__ import annotations

from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from collections.abc import Hashable


class _StrictLoader(yaml.SafeLoader):
    """`SafeLoader` that rejects duplicate mapping keys.

    PyYAML keeps the last value for a repeated key without complaint, while
    `docker compose` refuses the file. Tests need to fail the way compose does.
    """


def _construct_unique_mapping(
    loader: _StrictLoader,
    node: yaml.MappingNode,
) -> dict[Hashable, object]:
    seen: set[Hashable] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in seen:
            msg = f'duplicate key {key!r}'
            raise yaml.constructor.ConstructorError(
                None,
                None,
                msg,
                key_node.start_mark,
            )
        seen.add(key)
    return loader.construct_mapping(node, deep=True)


_StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def load_compose_strict(text: str) -> dict[str, object]:
    """Parse a compose document, failing on duplicate keys like compose does."""
    data = yaml.load(text, Loader=_StrictLoader)  # noqa: S506 - SafeLoader subclass
    assert isinstance(data, dict)
    return data
