"""Tests for the Homebridge Docker composition app."""

from __future__ import annotations

import json
import sys
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from tests.utils.compose_yaml import load_compose_strict
from ubo_app.constants import CONFIG_PATH

if TYPE_CHECKING:
    import pytest

DOCKER_SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app' / 'services' / '080-docker'


class HomeBridgeEntry(Protocol):
    """Protocol for the Homebridge ContainerEntry fields used in tests."""

    id: str
    label: str
    icon: str
    path: str
    registry: str
    is_composition: bool
    category: str | None
    ports: dict[str, int | list[int] | tuple[str, int] | None]
    supports_lan_toggle: bool


class HomeBridgeModule(Protocol):
    """Protocol for the Homebridge module members used by these tests."""

    COMPOSITIONS_PATH: Path
    HOME_BRIDGE_DATA_PATH: Path
    HOME_BRIDGE_COMPOSITION_ID: str
    HOME_BRIDGE_IMAGE: str
    HOME_BRIDGE_UI_PORT: int
    ENTRY: HomeBridgeEntry

    async def prepare_home_bridge(self) -> bool:
        """Render Homebridge composition files."""
        ...


def _import_home_bridge() -> HomeBridgeModule:
    """Import the Homebridge module as the Docker service would."""
    docker_path = str(DOCKER_SERVICE_PATH)
    if docker_path not in sys.path:
        sys.path.insert(0, docker_path)
    try:
        return cast('HomeBridgeModule', import_module('apps.home_bridge'))
    finally:
        if docker_path in sys.path:
            sys.path.remove(docker_path)


def _service(compose: dict[str, object], name: str) -> dict[str, object]:
    """Return one service entry from a parsed compose document."""
    services = cast('dict[str, dict[str, object]]', compose['services'])
    return services[name]


async def test_prepare_renders_host_network_compose_and_metadata(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Homebridge renders host-mode compose, persistent volume, and metadata."""
    hb = _import_home_bridge()
    compositions = tmp_path / 'compositions'
    data = tmp_path / 'homebridge'
    monkeypatch.setattr(hb, 'COMPOSITIONS_PATH', compositions)
    monkeypatch.setattr(hb, 'HOME_BRIDGE_DATA_PATH', data)
    monkeypatch.setattr(hb, '_detect_timezone', lambda: 'America/Los_Angeles')

    assert await hb.prepare_home_bridge()

    composition_dir = compositions / hb.HOME_BRIDGE_COMPOSITION_ID
    compose_path = composition_dir / 'docker-compose.yml'
    metadata_path = composition_dir / 'metadata.json'
    assert compose_path.is_file()
    assert metadata_path.is_file()
    assert data.is_dir()

    compose = load_compose_strict(compose_path.read_text())
    assert 'networks' not in compose

    service = _service(compose, 'homebridge')
    assert service['image'] == hb.HOME_BRIDGE_IMAGE
    assert service['container_name'] == 'homebridge'
    assert service['restart'] == 'unless-stopped'
    # Host networking is required for HomeKit mDNS (_hap._tcp) and HAP TCP
    # pairing; Compose rejects `ports:` and `networks:` alongside it.
    assert service['network_mode'] == 'host'
    assert 'ports' not in service
    assert 'networks' not in service
    # Official image runs s6-overlay as root and manages `/homebridge` perms.
    assert 'user' not in service
    assert service['environment'] == {'TZ': 'America/Los_Angeles'}
    assert service['volumes'] == [f'{data}:/homebridge']
    assert service['logging'] == {
        'driver': 'json-file',
        'options': {
            'max-size': '10m',
            'max-file': '1',
        },
    }

    metadata = json.loads(metadata_path.read_text())
    assert metadata['compose_id'] == hb.HOME_BRIDGE_COMPOSITION_ID
    assert metadata['label'] == hb.ENTRY.label
    assert metadata['icon'] == hb.ENTRY.icon
    assert f'http://{{{{hostname}}}}:{hb.HOME_BRIDGE_UI_PORT}' in (
        metadata['instructions']
    )


async def test_prepare_is_idempotent_and_preserves_existing_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Re-running prepare keeps user files in the persistent data directory."""
    hb = _import_home_bridge()
    compositions = tmp_path / 'compositions'
    data = tmp_path / 'homebridge'
    monkeypatch.setattr(hb, 'COMPOSITIONS_PATH', compositions)
    monkeypatch.setattr(hb, 'HOME_BRIDGE_DATA_PATH', data)

    assert await hb.prepare_home_bridge()
    config_file = data / 'config.json'
    config_file.write_text('{"bridge": {"name": "My Homebridge"}}')

    assert await hb.prepare_home_bridge()
    assert config_file.read_text() == '{"bridge": {"name": "My Homebridge"}}'


async def test_prepare_returns_false_on_write_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Filesystem failures during prepare return False rather than raising."""
    hb = _import_home_bridge()
    # Point COMPOSITIONS_PATH at a regular file so mkdir fails.
    blocker = tmp_path / 'not_a_dir'
    blocker.write_text('block')
    monkeypatch.setattr(hb, 'COMPOSITIONS_PATH', blocker)
    monkeypatch.setattr(hb, 'HOME_BRIDGE_DATA_PATH', tmp_path / 'homebridge')

    assert await hb.prepare_home_bridge() is False


def test_entry_metadata_and_persistent_data_path() -> None:
    """Homebridge registers as a Compose app with off-tree persistent data."""
    hb = _import_home_bridge()

    assert hb.ENTRY.id == 'home_bridge'
    assert hb.ENTRY.label == 'Home Bridge'
    assert hb.ENTRY.path == 'homebridge/homebridge:latest'
    assert hb.ENTRY.registry == 'docker.io'
    assert hb.ENTRY.is_composition is True
    assert hb.ENTRY.category == 'Home Automation'
    assert hb.ENTRY.ports == {'8581/tcp': 8581}
    assert hb.ENTRY.supports_lan_toggle is False

    # Persistent data lives under CONFIG_PATH and outside COMPOSITIONS_PATH so
    # `docker compose down -v` / uninstall cannot wipe user pairings or config.
    assert CONFIG_PATH in hb.HOME_BRIDGE_DATA_PATH.parents
    assert hb.COMPOSITIONS_PATH not in hb.HOME_BRIDGE_DATA_PATH.parents
    assert hb.HOME_BRIDGE_DATA_PATH != hb.COMPOSITIONS_PATH


def test_registered_in_apps_images_as_composition() -> None:
    """The global Docker app registry serves the Compose-backed Homebridge."""
    docker_path = str(DOCKER_SERVICE_PATH)
    if docker_path not in sys.path:
        sys.path.insert(0, docker_path)
    try:
        apps = import_module('apps')
        simple = import_module('apps.simple')
    finally:
        if docker_path in sys.path:
            sys.path.remove(docker_path)

    assert apps.IMAGES['home_bridge'].is_composition is True
    assert all(entry.id != 'home_bridge' for entry in simple.ENTRIES)
