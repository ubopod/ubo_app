"""Tests for updating and deleting an installed composition."""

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


def _fake_docker(
    module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    *,
    pull_code: int = 0,
    ps_output: bytes = b'',
) -> None:
    async def create(*args: str, **_: object) -> SimpleNamespace:
        is_pull = 'pull' in args
        return SimpleNamespace(
            returncode=pull_code if is_pull else 0,
            wait=AsyncMock(),
            communicate=AsyncMock(return_value=(ps_output, b'')),
        )

    monkeypatch.setattr(module.asyncio.subprocess, 'create_subprocess_exec', create)


@pytest.mark.parametrize(
    ('state', 'pull_code', 'reruns'),
    [
        ('running', 0, True),
        # An update may be the fix for a crash loop.
        ('restarting', 0, True),
        ('exited', 0, False),
        (None, 0, False),
        ('running', 1, False),
    ],
)
async def test_pull_reruns_only_a_running_app(
    composition: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    state: str | None,
    pull_code: int,
    *,
    reruns: bool,
) -> None:
    """A successful pull recreates a running app and never starts a stopped one."""
    ps_output = f'[{{"Service": "a", "State": "{state}"}}]'.encode() if state else b''
    _fake_docker(composition, monkeypatch, pull_code=pull_code, ps_output=ps_output)

    await composition.pull_composition(
        composition.DockerImageFetchCompositionEvent(image=APP),
    )

    if reruns:
        composition.run_composition.assert_awaited_once()
        assert composition.run_composition.await_args.args[0].image == APP
    else:
        composition.run_composition.assert_not_awaited()
    composition.check_composition.assert_awaited_once_with(id=APP)


async def test_failed_prepare_rechecks_instead_of_assuming_uninstalled(
    composition: ModuleType,
) -> None:
    """An update that fails to prepare leaves the real status in place."""
    composition.prepare_app.return_value = False

    await composition.pull_composition(
        composition.DockerImageFetchCompositionEvent(image=APP),
    )

    composition.check_composition.assert_awaited_once_with(id=APP)
    composition.store.dispatch.assert_not_called()


async def test_update_removes_only_untagged_replaced_images(
    composition: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A replaced image that is tagged elsewhere survives an update."""
    removed: list[str] = []

    async def output(_id: str, *args: str) -> str:
        if args[:2] == ('image', 'rm'):
            removed.append(args[2])
        if '{{len .RepoTags}}' in args:
            return {'old': '0', 'tagged': '1'}[args[-1]]
        return ''

    monkeypatch.setattr(composition, '_docker_output', output)

    await composition._remove_replaced_images(APP, {'old', 'tagged'})  # noqa: SLF001

    assert removed == ['old']


@pytest.mark.parametrize(
    ('before', 'after', 'message', 'replaced'),
    [
        ({'a', 'b'}, {'a', 'c'}, 'Updated to the latest version', {'b'}),
        ({'a', 'b'}, {'a', 'b'}, 'Already up to date', set()),
        (set(), {'a', 'b'}, 'All images pulled!', set()),
        # A first install that shares an image with another app.
        ({'a'}, {'a', 'b'}, 'All images pulled!', set()),
    ],
)
async def test_pull_reports_whether_anything_changed(
    composition: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    before: set[str],
    after: set[str],
    message: str,
    replaced: set[str],
) -> None:
    """The final notification tells an update from a no-op and an install."""
    _fake_docker(composition, monkeypatch)
    remove = AsyncMock()
    monkeypatch.setattr(composition, '_remove_replaced_images', remove)
    monkeypatch.setattr(
        composition, '_composition_image_ids', AsyncMock(side_effect=[before, after]),
    )

    await composition.pull_composition(
        composition.DockerImageFetchCompositionEvent(image=APP),
    )

    (action,) = composition.store.dispatch.call_args.args
    assert action.notification.content == message
    remove.assert_awaited_once_with(APP, replaced)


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
    ('app', 'status', 'offered'),
    [
        (APP, 'AVAILABLE', True),
        (APP, 'CREATED', True),
        (APP, 'STARTING', True),
        (APP, 'RUNNING', True),
        (APP, 'NOT_AVAILABLE', False),
        (APP, 'FETCHING', False),
        (APP, 'PROCESSING', False),
        # Single containers have no recreate-on-new-image path.
        ('portainer', 'RUNNING', False),
    ],
)
def test_update_is_offered_for_installed_compositions(
    monkeypatch: pytest.MonkeyPatch,
    app: str,
    status: str,
    *,
    offered: bool,
) -> None:
    """The menu offers Update exactly when a composition is installed and idle."""
    menus = _import('menus')
    store = MagicMock()
    actions: dict[str, object] = {}
    monkeypatch.setattr(menus, 'store', store)
    monkeypatch.setattr(menus, 'register_action', actions.__setitem__)
    monkeypatch.setattr(menus, 'unregister_action', MagicMock())
    image = menus.ImageState(
        id=app,
        label='App',
        instructions=None,
        status=menus.DockerItemStatus[status],
    )

    menus._update_docker_image_menu(image, None, expose_to_lan=False)  # noqa: SLF001

    items = store.dispatch.call_args.args[0].items
    assert ('update' in [item.key for item in items]) is offered
    if offered:
        actions[f'docker:update:{app}']()  # pyright: ignore[reportCallIssue]
        assert store.dispatch.call_args.args[0] == menus.DockerImageFetchAction(
            image=app,
        )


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
