"""Regression tests for critical and high-severity service review fixes."""

from __future__ import annotations

import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import pytest
from redux import InitAction

from tests.service_loader import load_service_modules
from ubo_app.utils.archive import safe_extract_archive
from ubo_app.utils.eeprom import UNAVAILABLE_SERIAL_NUMBER
from ubo_app.utils.process import run_subprocess

SERVICES_DIR = Path(__file__).resolve().parents[2] / 'ubo_app' / 'services'


def test_sensors_backoff_does_not_overflow_after_many_failures() -> None:
    """Backoff stays bounded and never raises OverflowError past 1024 failures."""
    (registry, drivers) = load_service_modules(
        SERVICES_DIR / '040-sensors',
        'registry',
        'drivers',
    )

    class _AlwaysFails:
        @property
        def temperature(self) -> float:
            raise OSError

    definition = registry.SensorDefinition(
        id='broken',
        label='Broken',
        manufacturer='Test',
        driver=registry.DriverSpec(module='fake', class_name='Fake'),
        addresses=(0x48,),
        entities=(
            registry.EntityDefinition(
                key='temperature',
                attribute='temperature',
                name='Temperature',
            ),
        ),
        min_read_interval=1.0,
    )
    sensor = drivers.ActiveSensor(
        device_id='broken@0x48',
        definition=definition,
        instance=_AlwaysFails(),
        consecutive_failures=2000,
    )

    readings = drivers.poll_entities(sensor, now=1000.0)
    assert readings == {'temperature': None}
    assert sensor.consecutive_failures == 2001
    assert sensor.next_read_at == pytest.approx(1000.0 + drivers.BACKOFF_MAX_SECONDS)


def test_kiosk_clients_script_blocks_shell_injection() -> None:
    """Malicious dashboard URLs are shell-quoted and unsafe schemes fall back."""
    (kiosk_config,) = load_service_modules(
        SERVICES_DIR / '055-kiosk',
        'kiosk_config',
    )
    from ubo_app.store.services.kiosk import (
        KioskDashboard,
        KioskPortRole,
        KioskPortSelection,
        KioskPortSelections,
    )

    selections = KioskPortSelections(
        hdmi_a_1=KioskPortSelection(role=KioskPortRole.BROWSER, dashboard_id='evil'),
        hdmi_a_2=KioskPortSelection(role=KioskPortRole.BROWSER, dashboard_id='bad'),
    )
    dashboards = (
        KioskDashboard(
            id='evil',
            name='Evil',
            url='http://example.com/?a=$(touch /tmp/pwn)&b="$HOME"',
        ),
        KioskDashboard(
            id='bad',
            name='Bad',
            url='javascript:alert(1)\nrm -rf /',
        ),
    )

    script = kiosk_config.generate_clients_script(selections, dashboards)
    # Single-quoted by shlex.quote so bash will never execute $(...) or expand $HOME.
    assert "'http://example.com/?a=$(touch /tmp/pwn)&b=\"$HOME\"'" in script
    # Unsafe scheme / newline URL falls back to local Web UI.
    assert 'javascript:alert' not in script
    assert 'rm -rf /' not in script


def test_docker_safe_extract_blocks_tar_slip_and_zip_slip(tmp_path: Path) -> None:
    """Tar Slip and Zip Slip payloads are rejected without writing outside target."""
    # Malicious tar.gz attempting traversal
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode='w:gz') as tf:
        info = tarfile.TarInfo(name='../escaped.txt')
        payload = b'pwned'
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))

    target = tmp_path / 'comp'
    target.mkdir()
    with pytest.raises(ValueError, match='unsafe archive path'):
        safe_extract_archive(tar_buf.getvalue(), target)
    assert not (tmp_path / 'escaped.txt').exists()

    # Malicious zip attempting traversal
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode='w') as zf:
        zf.writestr('../zip_escaped.txt', b'pwned')

    with pytest.raises(ValueError, match='unsafe archive path'):
        safe_extract_archive(zip_buf.getvalue(), target)
    assert not (tmp_path / 'zip_escaped.txt').exists()

    # Benign zip extracts cleanly
    ok_buf = io.BytesIO()
    with zipfile.ZipFile(ok_buf, mode='w') as zf:
        zf.writestr('config/app.conf', b'ok=1')
    safe_extract_archive(ok_buf.getvalue(), target)
    assert (target / 'config' / 'app.conf').read_bytes() == b'ok=1'


def _tar_gz(*members: tuple[tarfile.TarInfo, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for info, payload in members:
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def _without_tar_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make tarfile look like Debian 12's Python 3.11.2, which has no filters.

    The pods and the Pi CI runner use it: no ``data_filter`` and no ``filter``
    argument on ``extractall``, which raises ``TypeError`` if given one.
    """
    monkeypatch.delattr(tarfile, 'data_filter', raising=False)
    original = tarfile.TarFile.extractall

    def extractall(self: tarfile.TarFile, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        if 'filter' in kwargs:
            msg = "extractall() got an unexpected keyword argument 'filter'"
            raise TypeError(msg)
        original(self, *args, **kwargs)

    monkeypatch.setattr(tarfile.TarFile, 'extractall', extractall)


@pytest.mark.parametrize('has_tar_filters', [True, False])
def test_docker_safe_extract_tar_on_python_with_and_without_filters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    has_tar_filters: bool,  # noqa: FBT001
) -> None:
    """Tar archives extract, and unsafe entries are refused, on every Python."""
    if not has_tar_filters:
        _without_tar_filters(monkeypatch)
    target = tmp_path / 'comp'
    target.mkdir()

    safe_extract_archive(
        _tar_gz((tarfile.TarInfo('config/app.conf'), b'ok=1')),
        target,
    )
    assert (target / 'config' / 'app.conf').read_bytes() == b'ok=1'

    with pytest.raises(ValueError, match='unsafe archive path'):
        safe_extract_archive(
            _tar_gz((tarfile.TarInfo('/abs.txt'), b'pwned')),
            target,
        )

    link = tarfile.TarInfo('escape')
    link.type = tarfile.SYMTYPE
    link.linkname = '/etc'
    with pytest.raises(ValueError, match='link'):
        safe_extract_archive(_tar_gz((link, b'')), target)
    assert not (target / 'escape').exists()


def test_mcp_resolve_server_dir_rejects_empty_dot_and_nested(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_resolve_server_dir only accepts direct child directory names."""
    (mcp_servers,) = load_service_modules(
        SERVICES_DIR / '090-mcp',
        'mcp_servers',
    )
    monkeypatch.setattr(mcp_servers, 'MCP_SERVERS_PATH', tmp_path)

    for bad_id in ('', '.', '..', './', 'foo/bar', '../other', 'a\\b'):
        with pytest.raises(ValueError, match='Refusing'):
            mcp_servers._resolve_server_dir(bad_id)  # noqa: SLF001

    assert mcp_servers._resolve_server_dir('my_server') == (  # noqa: SLF001
        tmp_path / 'my_server'
    ).resolve()


def test_mqtt_device_serial_falls_back_on_unavailable_sentinel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UNAVAILABLE_SERIAL_NUMBER triggers fallback to get_pod_id()."""
    (topics,) = load_service_modules(
        SERVICES_DIR / '050-mqtt',
        'topics',
    )
    monkeypatch.setattr(topics, 'read_serial_number', lambda: UNAVAILABLE_SERIAL_NUMBER)
    monkeypatch.setattr(
        topics,
        'get_pod_id',
        lambda *, with_default=False: 'pod-abc-123' if with_default else None,
    )
    assert topics.device_serial() == 'pod_abc_123'


def test_notifications_clear_action_matches_by_id() -> None:
    """NotificationsClearAction removes a notification even with a distinct instance."""
    (notif_reducer,) = load_service_modules(
        SERVICES_DIR / '010-notifications',
        'reducer',
    )
    # Import action/state classes *after* loading the reducer so both reference
    # the exact same class objects even if an earlier test evicted sys.modules.
    from ubo_app.store.services.notifications import (
        Notification,
        NotificationsAddAction,
        NotificationsClearAction,
        NotificationsState,
    )

    original = Notification(id='notif-1', title='Hi', content='Original')
    reconstructed = Notification(id='notif-1', title='Hi', content='Reconstructed')

    state = NotificationsState(notifications=[], unread_count=0)
    add_res = notif_reducer.reducer(
        state,
        NotificationsAddAction(notification=original),
    )
    state_after_add = add_res.state if hasattr(add_res, 'state') else add_res
    assert len(state_after_add.notifications) == 1

    clear_res = notif_reducer.reducer(
        state_after_add,
        NotificationsClearAction(notification=reconstructed),
    )
    state_after_clear = clear_res.state if hasattr(clear_res, 'state') else clear_res
    assert state_after_clear.notifications == []


def test_chat_reducer_ignores_end_of_stream_audio_sentinel() -> None:
    """AudioPlayAudioSequenceAction(sample=None) does not re-arm is_audio_playing."""
    (chat_reducer,) = load_service_modules(
        SERVICES_DIR / '090-chat',
        'reducer',
    )
    # Import action/enum classes *after* loading the reducer so both reference
    # the exact same class objects even if an earlier test evicted sys.modules.
    from ubo_app.store.services.audio import (
        AudioPlayAudioSequenceAction,
        AudioSequenceSource,
    )
    from ubo_app.store.services.chat import ChatStartSessionAction

    init_state: Any = chat_reducer.reducer(None, InitAction())
    if hasattr(init_state, 'state'):
        init_state = init_state.state
    state: Any = chat_reducer.reducer(init_state, ChatStartSessionAction())
    if hasattr(state, 'state'):
        state = state.state
    assert state.is_active is True
    assert state.is_audio_playing is False

    res = chat_reducer.reducer(
        state,
        AudioPlayAudioSequenceAction(
            id='seq-1',
            index=0,
            sample=None,
            source=AudioSequenceSource.ASSISTANT_LIVE,
        ),
    )
    next_state = res.state if hasattr(res, 'state') else res
    assert next_state.is_audio_playing is False


async def test_run_subprocess_checks_exit_code_and_reaps_timeout() -> None:
    """run_subprocess raises CalledProcessError on check=True and kills on timeout."""
    rc, stdout, _ = await run_subprocess(
        sys.executable,
        '-c',
        'print("hello")',
        timeout=5,
        check=True,
    )
    assert rc == 0
    assert stdout.strip() == b'hello'

    with pytest.raises(subprocess.CalledProcessError) as exc_info:
        await run_subprocess(
            sys.executable,
            '-c',
            'import sys; sys.exit(7)',
            timeout=5,
            check=True,
        )
    assert exc_info.value.returncode == 7

    with pytest.raises(TimeoutError):
        await run_subprocess(
            sys.executable,
            '-c',
            'import time; time.sleep(10)',
            timeout=0.1,
        )
