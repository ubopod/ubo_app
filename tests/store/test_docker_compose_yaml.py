"""Tests for the compose renderer in `apps/_compose.py`."""

from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from tests.utils.compose_yaml import load_compose_strict

if TYPE_CHECKING:
    from types import ModuleType

DOCKER_SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app' / 'services' / '080-docker'


def _import(name: str) -> ModuleType:
    docker_path = str(DOCKER_SERVICE_PATH)
    sys.path.insert(0, docker_path)
    try:
        return import_module(name)
    finally:
        sys.path.remove(docker_path)


def test_list_items_are_indented_under_their_key() -> None:
    """`- item` sits deeper than its key, the way compose files are written."""
    compose = _import('apps._compose')
    text = compose.render_compose({'services': {'app': {'ports': ['8080:80']}}})
    assert text == 'services:\n  app:\n    ports:\n      - 8080:80\n'


def test_multiline_strings_render_as_literal_blocks() -> None:
    """A multi-line command is written as a `|` block and loads back unchanged."""
    compose = _import('apps._compose')
    script = 'mkdir -p /run/x\nexec /bin/true\n'
    text = compose.render_compose({'command': ['/bin/sh', '-ec', script]})
    assert '  - |\n    mkdir -p /run/x\n    exec /bin/true\n' in text
    assert load_compose_strict(text) == {'command': ['/bin/sh', '-ec', script]}


@pytest.mark.parametrize('expose_to_lan', [False, True])
def test_port_binding_rewrites_rendered_ports(*, expose_to_lan: bool) -> None:
    """`apply_compose_port_binding` still finds and rewrites rendered ports."""
    compose = _import('apps._compose')
    port_binding = _import('apps._port_binding')
    text = compose.render_compose(
        {'services': {'app': {'ports': ['127.0.0.1:1880:1880']}}},
    )

    patched = port_binding.apply_compose_port_binding(
        text,
        expose_to_lan=expose_to_lan,
    )

    expected = '1880:1880' if expose_to_lan else '127.0.0.1:1880:1880'
    assert load_compose_strict(patched) == {
        'services': {'app': {'ports': [expected]}},
    }
    if expose_to_lan:
        assert patched != text


def test_strict_loader_rejects_duplicate_keys() -> None:
    """The test loader fails on the exact error `docker compose` reported."""
    with pytest.raises(yaml.constructor.ConstructorError, match='extra_hosts'):
        load_compose_strict(
            'services:\n'
            '  ha:\n'
            '    extra_hosts:\n'
            '      - a:b\n'
            '    extra_hosts:\n'
            '      - c:d\n',
        )
