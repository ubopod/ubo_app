"""Monkeypatching for tests."""

from __future__ import annotations

import datetime
import random
import sys
import tracemalloc
from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from immutable import Immutable
    from redux.basic_types import SnapshotAtom

originals = {}


def _monkeypatch_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    from fake import Fake

    monkeypatch.setattr(socket, 'gethostname', lambda: 'test-hostname')

    monkeypatch.setattr(
        socket,
        'create_connection',
        lambda *args, **kwargs: Fake(args, kwargs),
    )
    original_socket_socket = socket.socket
    from ubo_app.constants import SERVER_SOCKET_PATH

    monkeypatch.setattr(
        socket,
        'socket',
        lambda *args, **kwargs: Fake(args, kwargs)
        if args and args[0] == SERVER_SOCKET_PATH
        else original_socket_socket(*args, **kwargs),
    )


def _monkeypatch_psutil(monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    import socket

    import psutil

    monkeypatch.setattr(psutil, 'cpu_percent', lambda **_: 50)
    monkeypatch.setattr(
        psutil,
        'virtual_memory',
        lambda *_: type('', (object,), {'percent': 50}),
    )
    # Everything below feeds `SystemState`, which is snapshotted — so each has
    # to be a fixed value rather than whatever the test machine happens to
    # report, or the store snapshot would never settle.
    monkeypatch.setattr(
        psutil,
        'disk_usage',
        lambda *_: type(
            '',
            (object,),
            {'total': 32 * 1024**3, 'used': 8 * 1024**3, 'free': 24 * 1024**3,
             'percent': 25.0},
        ),
    )
    # Constant counters mean the computed rate is always 0, which is exactly
    # what a snapshot wants.
    monkeypatch.setattr(
        psutil,
        'net_io_counters',
        lambda *_, **__: type(
            '',
            (object,),
            {'bytes_sent': 1024, 'bytes_recv': 2048},
        ),
    )
    monkeypatch.setattr(psutil, 'boot_time', lambda: 1700000000.0)
    # A fixed reading rather than an empty mapping: empty would send the
    # collector on to `/sys/class/thermal/thermal_zone0/temp`, which exists in
    # Docker and on the Pi and would report the host's real temperature.
    monkeypatch.setattr(
        psutil,
        'sensors_temperatures',
        lambda *_, **__: {
            'cpu_thermal': [type('', (object,), {'current': 42.0})],
        },
        raising=False,
    )
    monkeypatch.setattr(os, 'getloadavg', lambda: (0.0, 0.0, 0.0))
    monkeypatch.setattr(
        psutil,
        'net_if_addrs',
        lambda: {
            'eth0': [
                psutil._common.snicaddr(  # pyright: ignore [reportAttributeAccessIssue, reportPrivateImportUsage]  # noqa: SLF001
                    family=socket.AddressFamily.AF_INET,
                    address='192.168.1.1',
                    netmask='255.255.255.0',
                    broadcast='192.168.1.255',
                    ptp=None,
                ),
            ],
        },
    )


def _monkeypatch_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    from fake import Fake

    monkeypatch.setattr(
        'docker.from_env',
        lambda: Fake(_Fake__attrs={'ping': Fake(_Fake__return_value=False)}),
    )


def _monkeypatch_zeroconf(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep mDNS advertisements off the wire.

    The docker service advertises the gRPC control API over mDNS whenever gRPC
    access is on — which is the default — so without this the suite would open a
    real multicast socket per test and leave zeroconf's background threads
    running across tests.
    """
    from fake import Fake

    # The shared registry rather than the two module functions: consumers bind
    # those by name at import, so patching them would miss a module imported
    # before this fixture ran. Both functions resolve `_shared` at call time.
    monkeypatch.setattr('ubo_app.utils.zeroconf._shared', Fake())


def _monkeypatch_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the process timezone to UTC.

    `_monkeypatch_datetime` pins the instant, but that is only half of it: with
    no location set, the localization service publishes the clock via
    `datetime.now().astimezone()` (`010-localization/setup.py:402`), which
    renders it in the *system* zone. A UTC Docker container and a device on
    local time would otherwise disagree on `clock`/`date` — and the store
    snapshot with them. UTC keeps device and desktop on the same values.
    """
    import time

    monkeypatch.setenv('TZ', 'UTC')
    time.tzset()


def _monkeypatch_datetime(monkeypatch: pytest.MonkeyPatch) -> None:
    import datetime

    class DateTime(datetime.datetime):
        @classmethod
        def now(cls: type[DateTime], tz: datetime.tzinfo | None = None) -> DateTime:
            _ = tz
            return DateTime(2023, 1, 1, 0, 0, 0, tzinfo=datetime.UTC)

    monkeypatch.setattr(datetime, 'datetime', DateTime)

    # Mock time.time() only in error_handlers for deterministic ErrorReport timestamps
    # Global mock breaks timing-dependent services (status icons, polling, etc.)
    import ubo_app.utils.error_handlers as _error_handlers_module

    _real_time_module = _error_handlers_module.time

    class _DeterministicTimeProxy:
        """Proxy that intercepts time() but delegates everything else."""

        def time(self: _DeterministicTimeProxy) -> float:
            return 1672531200.0

        def __getattr__(self: _DeterministicTimeProxy, name: str) -> object:
            return getattr(_real_time_module, name)

    monkeypatch.setattr(_error_handlers_module, 'time', _DeterministicTimeProxy())


def _monkeypatch_uuid(monkeypatch: pytest.MonkeyPatch) -> None:
    import uuid

    counter = 0

    def debug_uuid4() -> uuid.UUID:
        nonlocal counter
        counter += 1
        import traceback

        from ubo_app.logger import logger

        generated_uuid = uuid.UUID(int=random.getrandbits(128))

        logger.debug(
            '`uuid.uuid4` is being called',
            extra={
                'traceback': '\n'.join(traceback.format_stack()[:-1]),
                'counter': counter,
                'generated_uuid': generated_uuid.hex,
            },
        )

        return generated_uuid

    from ubo_app.constants import DEBUG_TEST_UUID

    if DEBUG_TEST_UUID:
        monkeypatch.setattr('uuid.uuid4', debug_uuid4)
    else:
        monkeypatch.setattr(
            uuid,
            'uuid4',
            lambda: uuid.UUID(int=random.getrandbits(128)),
        )


def _monkeypatch_rpi_modules() -> None:
    from fake import Fake

    class FakeSensor(Fake):
        lux = 0.0
        temperature = 0.0
        ALS_50MS = 0

    class FakeSensorModule(Fake):
        PCT2075 = FakeSensor
        VEML7700 = FakeSensor

    sys.modules['adafruit_pct2075'] = FakeSensorModule()
    sys.modules['adafruit_veml7700'] = FakeSensorModule()
    sys.modules['i2c'] = Fake()


def _monkeypatch_piper() -> None:
    from fake import Fake

    sys.modules['piper.voice'] = Fake()


def _monkeypatch_aiohttp() -> None:
    from fake import Fake

    class FakeUpdateResponse(Fake):
        async def json(self: FakeUpdateResponse) -> dict[str, object]:
            return {
                'info': {
                    'version': '0.0.0',
                },
                'releases': {
                    '0.0.0': [
                        {
                            'upload_time': datetime.datetime.fromordinal(1).isoformat(),
                            'yanked': False,
                        },
                    ],
                },
            }

    class FakeClientSession(Fake):
        def get(
            self: FakeClientSession,
            url: str,
            **kwargs: dict[str, object],
        ) -> object:
            if url == 'https://pypi.org/pypi/ubo-app/json':
                return FakeUpdateResponse()
            parent = super()
            return parent.get(url, **kwargs)

    sys.modules['aiohttp'] = Fake(_Fake__attrs={'ClientSession': FakeClientSession})


def _monkeypatch_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    from pathlib import Path

    from fake import Fake

    original_subprocess_run = subprocess.run

    def fake_subprocess_run(
        command_: list[str | Path],
        *args: object,
        **kwargs: object,
    ) -> Fake:
        _ = args, kwargs
        here = Path().absolute()
        command = [
            c.relative_to(here).as_posix() if isinstance(c, Path) else c
            for c in command_
        ]
        if command[0] == '/usr/bin/env':
            # Setup scripts for tests
            if (
                command[1] == 'bash'
                and command[2].startswith('tests/')
                and command[2].endswith('setup.sh')
            ):
                return original_subprocess_run(command, *cast('Any', args), **kwargs)
            # Reboot and poweroff
            if command[1] == 'systemctl' and command[2] in {'reboot', 'poweroff'}:
                return Fake()
        if command[0] in {'cat', 'file', 'route'}:
            return original_subprocess_run(command, *cast('Any', args), **kwargs)
        msg = f'Unexpected `subprocess.run` command in test environment: {command}'
        raise ValueError(msg)

    monkeypatch.setattr(subprocess, 'run', fake_subprocess_run)


async def _fake_create_subprocess_exec(  # noqa: C901
    *_args: str,
    **kwargs: Any,  # noqa: ANN401
) -> object:
    from fake import Fake

    _ = kwargs
    command, *args = _args
    expected = False

    if command == '/usr/bin/env':
        command, *args = args

    if command == 'systemctl':
        if args[0] == '--user':
            args = args[1:]

        if args[0] in ('is-active', 'is-enabled'):
            expected = True

    if command in ('ip', 'nmcli', 'which') or command.endswith('/code'):
        expected = True

    if command == 'ping' and args[0] == '8.8.8.8':
        import asyncio

        packet_size_index = args.index('-s') + 1
        if packet_size_index < len(args):
            packet_size = int(args[packet_size_index])
        else:
            packet_size = 56

        class PingResponse:
            def __aiter__(self: PingResponse) -> AsyncIterator[bytes]:
                return self

            async def __anext__(self: PingResponse) -> bytes:
                await asyncio.sleep(1)
                return f'{packet_size + 8} bytes from'.encode()

            # The IP service reads with `readline()` (so it can race each read
            # against its end event), like the real `StreamReader`.
            async def readline(self: PingResponse) -> bytes:
                return await self.__anext__()

        return Fake(
            _Fake__attrs={
                'stdout': PingResponse(),
            },
        )

    if command == 'tailscale':
        return Fake()

    if command == 'dpkg-query' and args[-1] in (
        'docker',
        'raspberrypi-ui-mods',
        'rpi-connect',
        'route',
        'tailscale',
        'weston',
    ):
        expected = True

    if not expected:
        from ubo_app.logger import logger

        logger.info(
            'Unexpected `async_create_subprocess_exec` command in test environment:',
            extra={
                'args_': _args,
                'kwargs': kwargs,
            },
        )
        msg = (
            'Unexpected `async_create_subprocess_exec` command in test '
            f'environment: {command}'
        )
        raise ValueError(msg)

    return await originals['async_create_subprocess_exec'](*_args, **kwargs)


def _monkeypatch_asyncio_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    if '_fake_create_subprocess_exec' not in originals:
        originals['async_create_subprocess_exec'] = asyncio.create_subprocess_exec
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', _fake_create_subprocess_exec)


def _monkeypatch_pyaudio() -> None:
    """Monkeypatch PyAudio to avoid actual audio input/output."""
    from fake import Fake

    sys.modules['pyaudio'] = Fake(_Fake__attrs={'paInt16': 8})


def _monkeypatch_simpleaudio() -> None:
    """Mock simpleaudio in Docker, where there is no PCM device to open.

    A real Pi (``IS_RPI``) has the audio HAT and plays back fine, so it is left
    untouched; only the Docker/desktop runner — which has no PCM device and would
    raise ``SimpleaudioError`` (e.g. from the boot chime) — gets the fake.
    """
    from ubo_app.utils import IS_RPI

    if IS_RPI:
        return

    from fake import Fake

    sys.modules['simpleaudio'] = Fake(
        _Fake__attrs={
            '_simpleaudio': Fake(
                _Fake__attrs={
                    'SimpleaudioError': type('SimpleaudioError', (Exception,), {}),
                },
            ),
        },
    )


async def _mock_send_command(
    command: str = '',
    *_: object,
    has_output: bool = False,
    has_output_stream: bool = False,
) -> object:
    """Stand-in for ``ubo_app.utils.server.send_command`` in tests."""
    from ubo_app.store.services.ethernet import NetState

    # A stream (`has_output_stream`) is never available here: `None` is what
    # the real `send_command` returns when it can't reach the server.
    if has_output_stream:
        return None
    if has_output:
        return {'connection': NetState.CONNECTED}.get(command, 'done')
    return 0


@pytest.fixture
def mock_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock external resources."""
    random.seed(0)
    _monkeypatch_timezone(monkeypatch)
    _monkeypatch_datetime(monkeypatch)

    import atexit
    import importlib.metadata

    from fake import Fake

    import ubo_app.constants
    import ubo_app.utils.network
    import ubo_app.utils.serializer
    import ubo_app.utils.server
    from ubo_app.store.update_manager import (
        installed_versions as update_manager_installed_versions,
    )

    tracemalloc.start()

    monkeypatch.setattr(atexit, 'register', lambda _: None)
    monkeypatch.setattr(importlib.metadata, 'version', lambda _: '0.0.0')

    monkeypatch.setattr(ubo_app.constants, 'STORE_GRACE_PERIOD', 0.1)
    monkeypatch.setattr(ubo_app.constants, 'NOTIFICATIONS_FLASH_TIME', 1000)
    def snapshot_type_field(_: Immutable, serialized: SnapshotAtom) -> SnapshotAtom:
        return serialized

    monkeypatch.setattr(ubo_app.utils.serializer, 'add_type_field', snapshot_type_field)
    if store_main := sys.modules.get('ubo_app.store.main'):
        monkeypatch.setattr(store_main, 'add_type_field', snapshot_type_field)
    monkeypatch.setattr(
        ubo_app.utils.server,
        'send_command',
        _mock_send_command,
    )
    monkeypatch.setattr(
        ubo_app.utils.network,
        'has_gateway',
        Fake(
            _Fake__return_value=Fake(_Fake__await_value=True),
        ),
    )
    monkeypatch.setattr(
        update_manager_installed_versions,
        'get_installed_versions',
        list,
    )

    sys.modules['ubo_app.utils.secrets'] = Fake(
        _Fake__attrs={'read_secret': lambda _: None},
    )

    # picamera2 takes too long to get imported, slowing down tests
    sys.modules['picamera2.picamera2'] = Fake(
        _Fake__attrs={
            'capture_array': Fake(
                _Fake__return_value=np.zeros((1, 1, 3), dtype=np.uint8),
            ),
        },
    )

    # cv2 (OpenCV) requires native libraries not available in Docker test environment
    class FakeVideoCapture(Fake):
        def isOpened(self: FakeVideoCapture) -> bool:  # noqa: N802
            return False

        def read(self: FakeVideoCapture) -> tuple[bool, None]:
            return False, None

        def release(self: FakeVideoCapture) -> None:
            pass

    sys.modules['cv2'] = Fake(
        _Fake__attrs={
            'VideoCapture': lambda _: FakeVideoCapture(),
            'CAP_PROP_FRAME_WIDTH': 3,
            'CAP_PROP_FRAME_HEIGHT': 4,
            'CAP_PROP_FPS': 5,
            'COLOR_BGR2RGB': 4,
            'ROTATE_180': 1,
            'INTER_LINEAR': 1,
            'cvtColor': lambda img, _: img,
            'rotate': lambda img, _: img,
            'resize': lambda img, _size, **_: img,
            'error': Exception,
        },
    )

    sys.modules['ollama'] = Fake(
        _Fake__attrs={'list': lambda: Fake(_Fake__attrs={'models': []})},
    )

    _monkeypatch_socket(monkeypatch)
    _monkeypatch_psutil(monkeypatch)
    _monkeypatch_docker(monkeypatch)
    _monkeypatch_zeroconf(monkeypatch)
    _monkeypatch_uuid(monkeypatch)
    _monkeypatch_aiohttp()
    _monkeypatch_piper()
    _monkeypatch_rpi_modules()
    _monkeypatch_pyaudio()
    _monkeypatch_simpleaudio()
    _monkeypatch_subprocess(monkeypatch)
    _monkeypatch_asyncio_subprocess(monkeypatch)
