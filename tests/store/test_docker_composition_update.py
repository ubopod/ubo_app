"""Tests for deleting an installed composition."""

from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

if TYPE_CHECKING:
    from types import ModuleType

DOCKER_SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app' / 'services' / '080-docker'

APP = 'node_red'


def _import(name: str) -> ModuleType:
    """Import a Docker service module the way the service loader does."""
    docker_path = str(DOCKER_SERVICE_PATH)
    if docker_path not in sys.path:
        sys.path.insert(0, docker_path)
    try:
        return import_module(name)
    finally:
        if docker_path in sys.path:
            sys.path.remove(docker_path)


@pytest.fixture
def composition(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    """Load ``docker_composition`` with the store and the daemon faked."""
    module = _import('docker_composition')
    monkeypatch.setattr(module, 'COMPOSITIONS_PATH', tmp_path)
    monkeypatch.setattr(module, 'store', MagicMock())
    monkeypatch.setattr(module, '_warn_if_mqtt_bus_down', MagicMock())
    monkeypatch.setattr(module, 'log_async_process', AsyncMock())
    monkeypatch.setattr(module, 'prepare_app', AsyncMock(return_value=True))
    monkeypatch.setattr(module, 'get_composition_label', AsyncMock(return_value='App'))
    monkeypatch.setattr(
        module, '_get_composition_image_count', AsyncMock(return_value=1),
    )
    monkeypatch.setattr(module, '_stream_pull_output', AsyncMock())
    monkeypatch.setattr(module, 'run_composition', AsyncMock())
    monkeypatch.setattr(module, 'check_composition', AsyncMock())
    monkeypatch.setattr(module, 'IS_RPI', False)
    monkeypatch.setattr(module, 'secrets', MagicMock())
    return module


@pytest.mark.parametrize('app', ['immich', 'n8n'])
async def test_delete_and_reinstall_keep_data_kept_in_the_composition(
    composition: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app: str,
) -> None:
    """Photos, volumes and credentials survive, and a reinstall reuses them."""
    files = {
        'docker-compose.yml': 'original compose',
        '.env': 'DB_PASSWORD=original',
        'metadata.json': '{}',
        'library/photo.jpg': 'photo',
        'postgres/PG_VERSION': '14',
    }
    for name, content in files.items():
        path = tmp_path / app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    commands: list[tuple[str, ...]] = []

    async def create(*args: str, **_: object) -> SimpleNamespace:
        commands.append(args)
        return SimpleNamespace(communicate=AsyncMock(return_value=(b'', b'')))

    subprocess = composition.asyncio.subprocess
    monkeypatch.setattr(subprocess, 'create_subprocess_exec', create)

    await composition.remove_composition(
        composition.DockerImageRemoveCompositionEvent(image=app),
    )

    assert commands == [('docker', 'compose', 'down')]
    composition.secrets.clear_secret.assert_not_called()
    assert not (tmp_path / app / 'docker-compose.yml').exists()

    docker_app = _import('docker_app')
    monkeypatch.setattr(docker_app, 'COMPOSITIONS_PATH', tmp_path)
    monkeypatch.setattr(docker_app, 'store', MagicMock())
    entry = composition.IMAGES[app]
    monkeypatch.setitem(entry.prepare.__globals__, 'COMPOSITIONS_PATH', tmp_path)

    assert await docker_app.prepare_app(entry)

    for name, content in files.items():
        assert (tmp_path / app / name).read_text() == content


async def test_delete_still_wipes_an_app_that_keeps_nothing_there(
    composition: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Other apps still lose their volumes and composition directory."""
    (tmp_path / APP).mkdir()
    commands: list[tuple[str, ...]] = []

    async def create(*args: str, **_: object) -> SimpleNamespace:
        commands.append(args)
        return SimpleNamespace(communicate=AsyncMock(return_value=(b'', b'')))

    subprocess = composition.asyncio.subprocess
    monkeypatch.setattr(subprocess, 'create_subprocess_exec', create)

    await composition.remove_composition(
        composition.DockerImageRemoveCompositionEvent(image=APP),
    )

    assert commands == [('docker', 'compose', 'down', '-v')]
    assert not (tmp_path / APP).exists()


@pytest.mark.parametrize(
    ('app', 'keeps_data'),
    [
        ('hermes', True),
        ('home_assistant', True),
        ('home_bridge', True),
        ('node_red', True),
        ('openclaw', True),
        ('immich', True),
        ('n8n', True),
        ('pangolin', False),
    ],
)
def test_delete_dialog_says_what_happens_to_the_data(
    monkeypatch: pytest.MonkeyPatch,
    app: str,
    *,
    keeps_data: bool,
) -> None:
    """The dialog warns of data loss only for apps whose data is deleted."""
    menus = _import('menus')
    store = MagicMock()
    monkeypatch.setattr(menus, 'store', store)

    menus._show_delete_confirmation(app)  # noqa: SLF001

    content = store.dispatch.call_args.args[0].notification.content
    assert ('stays on this device' in content) is keeps_data
    assert ('permanently deleted' in content) is not keeps_data
