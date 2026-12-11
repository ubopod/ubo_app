"""Render Docker Compose files from plain data instead of string fragments.

Building the file as a dict makes a duplicated key (two ``extra_hosts:`` under
one service, say) impossible by construction, and leaves quoting to the YAML
emitter.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeAlias

import yaml

if TYPE_CHECKING:
    from collections.abc import Mapping

ComposeValue: TypeAlias = (
    str | int | bool | list['ComposeValue'] | dict[str, 'ComposeValue']
)


class _ComposeDumper(yaml.SafeDumper):
    """`SafeDumper` that indents list items under their key.

    PyYAML's default writes ``- item`` at the same column as its key.
    `apply_compose_port_binding` only rewrites ``ports:`` items indented deeper
    than the key, so the default would make it skip every port silently.
    """

    def increase_indent(
        self,
        flow: bool = False,  # noqa: FBT001, FBT002
        indentless: bool = False,  # noqa: ARG002, FBT001, FBT002
    ) -> None:
        super().increase_indent(flow=flow, indentless=False)


def _represent_str(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    """Write multi-line strings as ``|`` blocks so they stay readable."""
    style = '|' if '\n' in data else None
    return dumper.represent_scalar('tag:yaml.org,2002:str', data, style=style)


_ComposeDumper.add_representer(str, _represent_str)


def render_compose(data: Mapping[str, ComposeValue]) -> str:
    """Render a compose document, keeping the given key order."""
    return yaml.dump(
        dict(data),
        Dumper=_ComposeDumper,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
    )
