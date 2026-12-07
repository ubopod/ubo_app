"""LED ring brightness modes: Default, Auto (room light + night) and Manual."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.service_loader import load_service_modules

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/040-rgb-ring'

DAY = '12:00'
NIGHT = '03:00'


def _load() -> SimpleNamespace:
    reducer, brightness = load_service_modules(SERVICE_PATH, 'reducer', 'brightness')
    rgb_ring = importlib.import_module('ubo_app.store.services.rgb_ring')
    return SimpleNamespace(
        rgb_ring=rgb_ring,
        reducer=reducer.reducer,
        effective_brightness=brightness.effective_brightness,
        to_pwm=brightness.to_pwm,
    )


def _auto(ns: SimpleNamespace, *, lux: float | None, clock: str) -> float:
    return ns.effective_brightness(
        mode=ns.rgb_ring.RgbRingBrightnessMode.AUTO,
        manual_brightness=0.5,
        lux=lux,
        clock=clock,
    )


@pytest.mark.parametrize('lux', [None, 0.0, 5000.0])
@pytest.mark.parametrize('clock', [DAY, NIGHT])
def test_default_mode_is_full_brightness(lux: float | None, clock: str) -> None:
    """Default keeps today's behavior, whatever the room or the time."""
    ns = _load()

    assert (
        ns.effective_brightness(
            mode=ns.rgb_ring.RgbRingBrightnessMode.DEFAULT,
            manual_brightness=0.3,
            lux=lux,
            clock=clock,
        )
        == 1.0
    )


def test_manual_mode_uses_manual_brightness() -> None:
    """Manual runs at the level the user set, ignoring room and time."""
    ns = _load()

    assert (
        ns.effective_brightness(
            mode=ns.rgb_ring.RgbRingBrightnessMode.MANUAL,
            manual_brightness=0.4,
            lux=5000.0,
            clock=DAY,
        )
        == 0.4
    )


def test_auto_dark_room_is_dimmest_visible_level() -> None:
    """A pitch-dark room dims to the faintest level that still shows."""
    ns = _load()

    assert _auto(ns, lux=0.0, clock=DAY) == 0.02
    assert _auto(ns, lux=0.0, clock=NIGHT) == 0.02


def test_auto_bright_room_by_day_is_full() -> None:
    """A well-lit room by day gets full brightness."""
    ns = _load()

    assert _auto(ns, lux=1000.0, clock=DAY) == 1.0


def test_auto_night_caps_a_lit_room() -> None:
    """At night a lit room is still capped."""
    ns = _load()

    assert _auto(ns, lux=1000.0, clock=NIGHT) == 0.3


def test_auto_rises_with_room_light() -> None:
    """More light never means a dimmer ring, and the steps are distinct."""
    ns = _load()

    levels = [_auto(ns, lux=lux, clock=DAY) for lux in (0.5, 5, 30, 100, 300)]

    assert levels == sorted(levels)
    assert len(set(levels)) > 2


@pytest.mark.parametrize(('clock', 'expected'), [(DAY, 1.0), (NIGHT, 0.3)])
def test_auto_without_sensor_follows_time(clock: str, expected: float) -> None:
    """With no working sensor, the time of day alone decides."""
    ns = _load()

    assert _auto(ns, lux=None, clock=clock) == expected


@pytest.mark.parametrize(
    ('clock', 'is_night'),
    [('23:59', False), ('00:00', True), ('06:59', True), ('07:00', False)],
)
def test_night_window_edges(clock: str, *, is_night: bool) -> None:
    """The night window is midnight inclusive to 07:00 exclusive."""
    ns = _load()

    assert _auto(ns, lux=1000.0, clock=clock) == (0.3 if is_night else 1.0)


def test_set_mode_updates_state() -> None:
    """The settings menu's action changes the stored mode."""
    ns = _load()
    mode = ns.rgb_ring.RgbRingBrightnessMode

    state = ns.reducer(
        ns.rgb_ring.RgbRingState(is_busy=False, brightness_mode=mode.DEFAULT),
        ns.rgb_ring.RgbRingSetBrightnessModeAction(mode=mode.AUTO),
    )

    assert state.brightness_mode == mode.AUTO


@pytest.mark.parametrize(
    ('start', 'amount', 'expected'),
    [(0.5, 0.1, 0.6), (0.5, -0.1, 0.4), (1.0, 0.1, 1.0), (0.1, -0.1, 0.1)],
)
def test_change_manual_brightness_clamps_and_switches_to_manual(
    start: float,
    amount: float,
    expected: float,
) -> None:
    """Stepping the level stays within 10-100% and implies the Manual mode."""
    ns = _load()
    mode = ns.rgb_ring.RgbRingBrightnessMode

    state = ns.reducer(
        ns.rgb_ring.RgbRingState(
            is_busy=False,
            brightness_mode=mode.AUTO,
            manual_brightness=start,
        ),
        ns.rgb_ring.RgbRingChangeManualBrightnessAction(amount=amount),
    )

    assert state.manual_brightness == expected
    assert state.brightness_mode == mode.MANUAL


def test_to_pwm_keeps_full_brightness() -> None:
    """Default mode still drives the ring at full duty, as before."""
    ns = _load()

    assert ns.to_pwm(1.0) == 1.0


def test_to_pwm_dark_room_is_the_hardware_minimum() -> None:
    """The dark-room level is one 8-bit step: the dimmest that still lights."""
    ns = _load()

    assert round(ns.to_pwm(0.02) * 255) == 1


@pytest.mark.parametrize(('level', 'max_step'), [(0.1, 2), (0.5, 56)])
def test_to_pwm_is_perceptual(level: float, max_step: int) -> None:
    """Low levels get far less duty than their percentage: the eye is nonlinear."""
    ns = _load()

    assert round(ns.to_pwm(level) * 255) <= max_step


def test_to_pwm_is_monotonic() -> None:
    """A higher level never drives the ring dimmer."""
    ns = _load()

    duties = [ns.to_pwm(step / 10) for step in range(1, 11)]

    assert duties == sorted(duties)


@pytest.mark.parametrize('lux', [12.5, None])
def test_set_ambient_lux_updates_state(lux: float | None) -> None:
    """A reading taken while the ring was dark becomes the trusted room light."""
    ns = _load()

    state = ns.reducer(
        ns.rgb_ring.RgbRingState(is_busy=False, ambient_lux=3.0),
        ns.rgb_ring.RgbRingSetAmbientLuxAction(lux=lux),
    )

    assert state.ambient_lux == lux


@pytest.mark.parametrize('is_lit', [True, False, None])
def test_set_is_lit_updates_state(*, is_lit: bool | None) -> None:
    """The daemon's lit/dark stream lands in state; ``None`` means unknown."""
    ns = _load()

    state = ns.reducer(
        ns.rgb_ring.RgbRingState(is_busy=False),
        ns.rgb_ring.RgbRingSetIsLitAction(is_lit=is_lit),
    )

    assert state.is_lit is is_lit


def test_led_pulse_remains_visible_at_dark_room_min_pwm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At dark-room ``MIN_PWM``, ``pulse`` must still light up."""
    import importlib.util
    import sys
    import threading
    import time
    from unittest.mock import MagicMock

    led_path = Path(__file__).parents[2] / 'ubo_app/system/system_manager/led.py'
    monkeypatch.setitem(sys.modules, 'board', MagicMock())
    monkeypatch.setitem(sys.modules, 'neopixel', MagicMock())
    original_read_text = Path.read_text
    monkeypatch.setattr(
        Path,
        'read_text',
        lambda self, *args, **kwargs: 'Raspberry Pi 4'
        if str(self) == '/proc/device-tree/model'
        else original_read_text(self, *args, **kwargs),
    )

    spec = importlib.util.spec_from_file_location('led_under_test', led_path)
    assert spec is not None
    assert spec.loader is not None
    led_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(led_module)

    ns = _load()
    frames: list[tuple[int, int, int]] = []

    class _RecordingPixels:
        def __init__(self) -> None:
            self.current: tuple[int, int, int] = (0, 0, 0)

        def fill(self, color: tuple[float, float, float]) -> None:
            # Hardware pixel buffers truncate floats via int().
            self.current = (int(color[0]), int(color[1]), int(color[2]))

        def show(self) -> None:
            frames.append(self.current)

        def __iter__(self) -> object:
            return iter([self.current])

    manager = led_module.LEDManager.__new__(led_module.LEDManager)
    manager.led_ring_present = True
    manager._stop = False  # noqa: SLF001
    manager.brightness = ns.to_pwm(0.0)
    manager.is_lit = False
    manager._lit_version = 0  # noqa: SLF001
    manager._lit_changed = threading.Condition()  # noqa: SLF001
    manager.pixels = _RecordingPixels()
    monkeypatch.setattr(time, 'sleep', lambda _: None)

    manager.pulse((255, 255, 255), wait=1, repetitions=1)

    assert (1, 1, 1) in frames
    assert frames[0] == (0, 0, 0)
    assert frames[-1] == (0, 0, 0)


async def test_mock_environment_send_command_stream_is_awaitable_none() -> None:
    """``send_command(..., has_output_stream=True)`` must await to ``None``."""
    from tests.fixtures.mock_environment import _mock_send_command
    from ubo_app.store.services.ethernet import NetState

    assert await _mock_send_command('led', 'watch', has_output_stream=True) is None
    assert await _mock_send_command('connection', has_output=True) == (
        NetState.CONNECTED
    )
    assert await _mock_send_command('other', has_output=True) == 'done'
    assert await _mock_send_command('other') == 0


async def test_watch_ring_ignores_unexpected_lines_resyncs_on_reconnect_and_cancels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_watch_ring`` validates lines, triggers reconnect, and cancels cleanly."""
    import asyncio
    from unittest.mock import MagicMock

    (ambient,) = load_service_modules(SERVICE_PATH, 'ambient')
    dispatched: list[object] = []
    reconnects: list[None] = []
    fake_store = MagicMock()
    fake_store.dispatch.side_effect = dispatched.append
    monkeypatch.setattr(ambient, 'store', fake_store)
    monkeypatch.setattr(ambient, 'RECONNECT_SECONDS', 0.01)

    second_connected = asyncio.Event()
    attempt = 0

    async def fake_send_command(*_args: object, **_kwargs: object) -> object:
        nonlocal attempt
        attempt += 1
        current = attempt

        async def _stream() -> object:
            if current == 1:
                yield 'bogus'
                yield 'dark'
                return  # simulate daemon restart
            yield 'lit'
            second_connected.set()
            await asyncio.Event().wait()

        return _stream()

    monkeypatch.setattr(ambient, 'send_command', fake_send_command)
    end_event = asyncio.Event()
    task = asyncio.create_task(
        ambient._watch_ring(  # noqa: SLF001
            end_event,
            on_reconnect=lambda: reconnects.append(None),
        ),
    )

    await asyncio.wait_for(second_connected.wait(), timeout=2)
    task.cancel()
    await asyncio.wait_for(task, timeout=2)

    is_lit_values = [action.is_lit for action in dispatched]  # type: ignore[attr-defined]
    assert is_lit_values == [False, None, True]
    assert len(reconnects) == 1


def test_watch_lit_exits_when_peer_socket_closes_while_dark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A disconnected ``led watch`` client must not leak a thread while dark."""
    import importlib.util
    import select
    import socket
    import sys
    import threading
    from unittest.mock import MagicMock

    led_path = Path(__file__).parents[2] / 'ubo_app/system/system_manager/led.py'
    monkeypatch.setitem(sys.modules, 'board', MagicMock())
    monkeypatch.setitem(sys.modules, 'neopixel', MagicMock())
    original_read_text = Path.read_text
    monkeypatch.setattr(
        Path,
        'read_text',
        lambda self, *args, **kwargs: 'Raspberry Pi 4'
        if str(self) == '/proc/device-tree/model'
        else original_read_text(self, *args, **kwargs),
    )
    spec = importlib.util.spec_from_file_location('led_watch_under_test', led_path)
    assert spec is not None
    assert spec.loader is not None
    led_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(led_module)

    manager = led_module.LEDManager.__new__(led_module.LEDManager)
    manager.is_lit = False
    manager._lit_version = 0  # noqa: SLF001
    manager._lit_changed = threading.Condition()  # noqa: SLF001

    server_sock, client_sock = socket.socketpair()

    def _peer_closed() -> bool:
        readable, _, _ = select.select([server_sock], [], [], 0)
        return bool(readable) and server_sock.recv(1, socket.MSG_PEEK) == b''

    received: list[str] = []

    def _consume() -> None:
        received.extend(
            manager.watch_lit(is_closed=_peer_closed, poll_interval=0.02),
        )

    watcher = threading.Thread(target=_consume, daemon=True)
    watcher.start()
    client_sock.close()
    watcher.join(timeout=2)
    server_sock.close()

    assert not watcher.is_alive()
    assert received == ['dark']


def test_brightness_page_text_uses_lvgl_safe_ascii() -> None:
    """Status text must stay ASCII so LVGL's Montserrat font renders every glyph."""
    (menu,) = load_service_modules(SERVICE_PATH, 'menu')
    text = menu._page_text(0.5)  # noqa: SLF001

    assert text.isascii()
    assert '50%' in text


def test_rgb_ring_persisted_fields_use_default_factory_and_handle_invalid_enum() -> (
    None
):
    """Persisted RGB ring fields load via default_factory and guard bad enums."""
    from dataclasses import MISSING, fields

    from ubo_app.store.services.rgb_ring import (
        RgbRingBrightnessMode,
        RgbRingState,
        _parse_brightness_mode,
    )

    by_name = {f.name: f for f in fields(RgbRingState)}
    for name in ('brightness_mode', 'manual_brightness'):
        assert by_name[name].default is MISSING
        assert by_name[name].default_factory is not MISSING
    assert _parse_brightness_mode('bogus') == RgbRingBrightnessMode.DEFAULT
