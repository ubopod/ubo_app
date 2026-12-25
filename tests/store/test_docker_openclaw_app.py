"""Tests for the OpenClaw Docker composition app."""

from __future__ import annotations

import json
import sys
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from tests.utils.compose_yaml import load_compose_strict
from ubo_app.constants import CONFIG_PATH
from ubo_app.utils import secrets

if TYPE_CHECKING:
    import pytest

DOCKER_SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app' / 'services' / '080-docker'


class SecretsModule(Protocol):
    """Protocol for the secrets module attributes patched by these tests."""

    SECRETS_PATH: Path


class OpenClawEntryProtocol(Protocol):
    """Subset of ContainerEntry fields asserted by these tests."""

    id: str
    path: str
    registry: str
    is_composition: bool
    category: str | None
    supports_lan_toggle: bool
    apply_lan_config: object
    ports: dict[str, int | list[int] | tuple[str, int] | None]
    secret_keys: tuple[str, ...]


class OpenClawModule(Protocol):
    """Protocol for the OpenClaw module members used by these tests."""

    COMPOSITIONS_PATH: Path
    OPENCLAW_DATA_PATH: Path
    OPENCLAW_COMPOSITION_ID: str
    OPENCLAW_GATEWAY_PORT: int
    OPENCLAW_BRIDGE_PORT: int
    OPENCLAW_GATEWAY_TOKEN_SECRET: str
    ENTRY: OpenClawEntryProtocol
    secrets: SecretsModule

    async def prepare_openclaw(self) -> bool:
        """Prepare OpenClaw composition files."""
        ...

    def is_openclaw_configured(self) -> bool:
        """Return whether composition files are present."""
        ...


def _import_openclaw() -> OpenClawModule:
    """Import the OpenClaw module as the Docker service would."""
    docker_path = str(DOCKER_SERVICE_PATH)
    if docker_path not in sys.path:
        sys.path.insert(0, docker_path)
    try:
        return cast('OpenClawModule', import_module('apps.openclaw'))
    finally:
        if docker_path in sys.path:
            sys.path.remove(docker_path)


def _apply_port_binding(text: str, *, expose_to_lan: bool) -> str:
    """Run the Docker service's compose port-binding helper."""
    docker_path = str(DOCKER_SERVICE_PATH)
    if docker_path not in sys.path:
        sys.path.insert(0, docker_path)
    try:
        module = import_module('apps._port_binding')
        return cast(
            'str',
            module.apply_compose_port_binding(text, expose_to_lan=expose_to_lan),
        )
    finally:
        if docker_path in sys.path:
            sys.path.remove(docker_path)


def _setup_openclaw(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    resolved: dict[str, str] | None = None,
) -> tuple[OpenClawModule, list[str]]:
    """Patch OpenClaw paths, secrets, interactive form, and notifications."""
    oc = _import_openclaw()
    fake_secrets = tmp_path / '.secrets.env'
    fake_secrets.write_text('')
    monkeypatch.setattr(secrets, 'SECRETS_PATH', fake_secrets)
    monkeypatch.setattr(oc.secrets, 'SECRETS_PATH', fake_secrets)
    monkeypatch.setattr(oc, 'COMPOSITIONS_PATH', tmp_path / 'compositions')
    monkeypatch.setattr(oc, 'OPENCLAW_DATA_PATH', tmp_path / 'openclaw-data')
    monkeypatch.setattr(oc, '_detect_timezone', lambda: 'UTC')

    async def _fake_configure() -> dict[str, str] | None:
        return resolved

    monkeypatch.setattr(oc, 'configure_openclaw', _fake_configure)

    notified_tokens: list[str] = []
    monkeypatch.setattr(
        oc,
        '_dispatch_openclaw_notification',
        notified_tokens.append,
    )
    monkeypatch.setattr(
        oc,
        '_dispatch_openclaw_cancelled_notification',
        lambda _reason: None,
    )
    return oc, notified_tokens


async def test_prepare_renders_offline_compose_with_profiled_cli_and_no_build(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """OpenClaw renders locally without `build:`, profiling `openclaw-cli`."""
    oc, notified = _setup_openclaw(
        monkeypatch,
        tmp_path,
        resolved={'OPENAI_API_KEY': 'sk-test-123'},
    )

    assert await oc.prepare_openclaw()
    assert len(notified) == 1

    composition_dir = tmp_path / 'compositions' / 'openclaw'
    data_dir = tmp_path / 'openclaw-data'
    compose_text = (composition_dir / 'docker-compose.yml').read_text()
    compose = load_compose_strict(compose_text)
    services = cast('dict[str, dict[str, object]]', compose['services'])
    assert list(services) == ['openclaw-gateway', 'openclaw-cli']

    gateway = services['openclaw-gateway']
    assert 'build' not in gateway
    assert gateway['image'] == '${OPENCLAW_IMAGE:-ghcr.io/openclaw/openclaw:latest}'
    assert gateway['container_name'] == 'openclaw-gateway'
    assert gateway['user'] == '${OPENCLAW_UID:-1000}:${OPENCLAW_GID:-1000}'
    assert gateway['init'] is True
    assert gateway['restart'] == 'unless-stopped'
    assert gateway['ports'] == [
        '127.0.0.1:${OPENCLAW_GATEWAY_PORT:-18789}:18789',
        '127.0.0.1:${OPENCLAW_BRIDGE_PORT:-18790}:18790',
    ]
    assert gateway['logging'] == {
        'driver': 'json-file',
        'options': {'max-size': '10m', 'max-file': '1'},
    }

    cli = services['openclaw-cli']
    # Profiled so `docker compose up -d` never launches the bare CLI container.
    assert cli['profiles'] == ['cli']
    assert cli['network_mode'] == 'service:openclaw-gateway'
    assert cli['pid'] == 'service:openclaw-gateway'
    assert cli['entrypoint'] == ['node', 'dist/index.js']

    # LAN toggle strips 127.0.0.1 while preserving ${OPENCLAW_*_PORT:-...}.
    lan_text = _apply_port_binding(compose_text, expose_to_lan=True)
    lan_gateway = cast(
        'dict[str, dict[str, object]]',
        load_compose_strict(lan_text)['services'],
    )['openclaw-gateway']
    assert lan_gateway['ports'] == [
        '${OPENCLAW_GATEWAY_PORT:-18789}:18789',
        '${OPENCLAW_BRIDGE_PORT:-18790}:18790',
    ]

    # Persistent dirs live outside COMPOSITIONS_PATH and user .env is 0600.
    docker_env = (composition_dir / '.env').read_text()
    assert f'OPENCLAW_CONFIG_DIR={data_dir / "config"}' in docker_env
    assert f'OPENCLAW_WORKSPACE_DIR={data_dir / "workspace"}' in docker_env
    assert (
        f'OPENCLAW_AUTH_PROFILE_SECRET_DIR={data_dir / "auth-profile-secrets"}'
        in docker_env
    )
    user_env = data_dir / 'config' / '.env'
    assert user_env.read_text() == 'OPENAI_API_KEY=sk-test-123\n'
    assert user_env.stat().st_mode & 0o077 == 0


async def test_prepare_strips_removed_insecure_auth_keys_from_openclaw_json(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Legacy allowInsecureAuth and dangerouslyDisableDeviceAuth are stripped.

    Upstream removed ``allowInsecureAuth`` from ``gateway.controlUi``'s strict
    Zod schema (causing startup validation failures) and deprecated
    ``dangerouslyDisableDeviceAuth`` once pure-JS Ed25519 pairing landed.
    """
    oc, _ = _setup_openclaw(monkeypatch, tmp_path, resolved={})
    config_path = tmp_path / 'openclaw-data' / 'config' / 'openclaw.json'
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        json.dumps(
            {
                'agents': {'defaults': {'model': 'openai/gpt-5'}},
                'gateway': {
                    'mode': 'local',
                    'controlUi': {
                        'allowInsecureAuth': True,
                        'dangerouslyDisableDeviceAuth': True,
                    },
                },
            },
        ),
    )

    assert await oc.prepare_openclaw()

    updated = json.loads(config_path.read_text())
    assert updated['agents'] == {'defaults': {'model': 'openai/gpt-5'}}
    assert updated['gateway']['mode'] == 'local'
    control_ui = updated['gateway']['controlUi']
    assert 'allowInsecureAuth' not in control_ui
    assert 'dangerouslyDisableDeviceAuth' not in control_ui
    assert 'http://localhost:18789' in control_ui['allowedOrigins']
    assert 'http://127.0.0.1:18789' in control_ui['allowedOrigins']


async def test_prepare_notifies_only_on_first_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Subsequent starts reuse existing config without spamming notifications."""
    oc, notified = _setup_openclaw(monkeypatch, tmp_path, resolved={})

    assert await oc.prepare_openclaw()
    assert oc.is_openclaw_configured()
    assert len(notified) == 1

    # Second prepare (e.g. restart / LAN toggle) must not re-prompt or notify.
    async def _should_not_prompt() -> dict[str, str] | None:
        msg = 'configure_openclaw should not run when already configured'
        raise AssertionError(msg)

    monkeypatch.setattr(oc, 'configure_openclaw', _should_not_prompt)
    assert await oc.prepare_openclaw()
    assert len(notified) == 1


async def test_prepare_returns_false_when_cancelled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cancelling the setup form aborts prepare cleanly."""
    oc, notified = _setup_openclaw(monkeypatch, tmp_path, resolved=None)

    assert not await oc.prepare_openclaw()
    assert notified == []
    assert not (tmp_path / 'compositions' / 'openclaw' / 'docker-compose.yml').exists()


def test_entry_metadata_and_off_tree_data_path() -> None:
    """OpenClaw entry matches registry contract and stores data off-tree."""
    oc = _import_openclaw()

    assert oc.ENTRY.id == 'openclaw'
    assert oc.ENTRY.path == 'openclaw/openclaw:latest'
    assert oc.ENTRY.registry == 'ghcr.io'
    assert oc.ENTRY.is_composition is True
    assert oc.ENTRY.category == 'AI Agents'
    assert oc.ENTRY.supports_lan_toggle is True
    assert oc.ENTRY.apply_lan_config is None
    assert oc.ENTRY.ports == {'18789/tcp': 18789, '18790/tcp': 18790}

    assert CONFIG_PATH in oc.OPENCLAW_DATA_PATH.parents
    assert oc.COMPOSITIONS_PATH not in oc.OPENCLAW_DATA_PATH.parents


async def test_prepare_moves_state_from_the_2_1_location(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2.1 kept state in the composition directory, which Delete removes."""
    oc, _ = _setup_openclaw(monkeypatch, tmp_path, resolved={})
    old = tmp_path / 'compositions' / 'openclaw'
    for name in ('config', 'workspace', 'auth-profile-secrets'):
        (old / name).mkdir(parents=True)
        (old / name / 'mine.txt').write_text(name)
    (old / 'docker-compose.yml').write_text('services: {}\n')

    assert await oc.prepare_openclaw()

    data = tmp_path / 'openclaw-data'
    for name in ('config', 'workspace', 'auth-profile-secrets'):
        assert (data / name / 'mine.txt').read_text() == name
        assert not (old / name).exists()


async def test_prepare_does_not_overwrite_current_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """State already in the current location wins over a leftover 2.1 copy."""
    oc, _ = _setup_openclaw(monkeypatch, tmp_path, resolved={})
    old = tmp_path / 'compositions' / 'openclaw' / 'workspace'
    current = tmp_path / 'openclaw-data' / 'workspace'
    for path, text in ((old, 'old'), (current, 'current')):
        path.mkdir(parents=True)
        (path / 'mine.txt').write_text(text)

    assert await oc.prepare_openclaw()

    assert (current / 'mine.txt').read_text() == 'current'
    assert (old / 'mine.txt').read_text() == 'old'
