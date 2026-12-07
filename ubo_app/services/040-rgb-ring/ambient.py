"""Trust the light sensor only while the ring has been dark for a while.

The ring sits next to the ambient light sensor. Trusting a reading taken while
it is lit would brighten the ring in Auto mode, which raises the reading, and
so on. So the LED daemon streams the ring's lit/dark changes (`led watch`),
and a reading becomes the room's light level (`ambient_lux`) only once the
ring has been dark for `DARK_SETTLE_SECONDS`. While it is lit, the last
trusted reading is kept. Nothing here polls: it reacts to the daemon's stream
and to the readings the sensors service already publishes.
"""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING

from ubo_app.logger import logger
from ubo_app.store.main import store
from ubo_app.store.services.rgb_ring import (
    RgbRingSetAmbientLuxAction,
    RgbRingSetIsLitAction,
)
from ubo_app.store.services.sensors import SensorStatus
from ubo_app.utils.async_ import create_task
from ubo_app.utils.server import send_command

if TYPE_CHECKING:
    from collections.abc import Callable

    from ubo_app.store.main import RootState

ILLUMINANCE_KEY = 'illuminance'

# The sensor is read once a second and integrates for ~50 ms, so a reading in
# the store is at most ~1 s old: after 2 s of darkness it can't include the
# ring's own light.
DARK_SETTLE_SECONDS = 2.0
# The stream only ends when the system manager restarts or the socket fails.
RECONNECT_SECONDS = 5.0


def room_lux(state: RootState) -> float | None:
    """Return the on-board light sensor's lux, or ``None`` if it isn't working.

    The legacy ``state.sensors.light`` slot reports 0.0 when the sensor is
    absent, which would read as a pitch-dark room, so it isn't used here.
    """
    sensors = getattr(state, 'sensors', None)
    if sensors is None:
        return None
    for device in sensors.devices.values():
        if not device.is_builtin or device.status != SensorStatus.ACTIVE:
            continue
        for entity in device.entities:
            if entity.key == ILLUMINANCE_KEY and entity.value is not None:
                return entity.value
    return None


@store.with_state(lambda state: (room_lux(state), state.rgb_ring.ambient_lux))
def _trust_reading(readings: tuple[float | None, float | None]) -> None:
    """Accept the current reading as the room's light level, if it changed."""
    reading, ambient_lux = readings
    lux = None if reading is None else round(reading, 1)
    if lux != ambient_lux:
        store.dispatch(RgbRingSetAmbientLuxAction(lux=lux))


async def _consume_lit_stream(
    end_event: asyncio.Event,
    *,
    had_connection: bool,
    on_reconnect: Callable[[], None] | None,
) -> bool:
    """Read one ``led watch`` stream; return whether any valid state arrived."""
    stream = await send_command('led', 'watch', has_output_stream=True)
    if stream is None:
        return False
    is_known = False
    async for line in stream:
        if end_event.is_set():
            return is_known
        if line not in ('lit', 'dark'):
            logger.warning(
                'RGB Ring: unexpected lit/dark stream value',
                extra={'line': line},
            )
            continue
        if not is_known and had_connection and on_reconnect is not None:
            on_reconnect()
        store.dispatch(RgbRingSetIsLitAction(is_lit=line == 'lit'))
        is_known = True
    return is_known


async def _watch_ring(
    end_event: asyncio.Event,
    *,
    on_reconnect: Callable[[], None] | None = None,
) -> None:
    """Mirror the daemon's lit/dark stream into ``state.rgb_ring.is_lit``."""
    had_connection = False
    while not end_event.is_set():
        is_known = False
        try:
            is_known = await _consume_lit_stream(
                end_event,
                had_connection=had_connection,
                on_reconnect=on_reconnect,
            )
            had_connection = had_connection or is_known
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception('RGB Ring: lit/dark stream failed')
        if end_event.is_set():
            return
        if is_known:
            # Until the stream is back the ring's state is unknown, so no
            # reading is trusted.
            store.dispatch(RgbRingSetIsLitAction(is_lit=None))
        try:
            await asyncio.sleep(RECONNECT_SECONDS)
        except asyncio.CancelledError:
            return


def _start_watch_task(
    *,
    on_reconnect: Callable[[], None] | None,
) -> Callable[[], None]:
    """Launch ``_watch_ring`` and return a teardown callable that cancels it."""
    end_event = asyncio.Event()
    watch_task: list[asyncio.Task[None]] = []

    def _track(task: asyncio.Task[None]) -> None:
        watch_task.append(task)
        if end_event.is_set():
            task.cancel()

    def _stop() -> None:
        end_event.set()
        for task in watch_task:
            task.get_loop().call_soon_threadsafe(task.cancel)

    create_task(
        _watch_ring(end_event, on_reconnect=on_reconnect),
        callback=_track,
    )
    return _stop


def register_ambient_light(
    *,
    on_reconnect: Callable[[], None] | None = None,
) -> list[Callable[[], None]]:
    """Start trusting readings taken in the dark; return the teardown callables."""
    is_settled = threading.Event()
    lock = threading.Lock()
    # Bumped on every lit/dark change, so a settle timer that fires after the
    # ring lit up again knows it is stale.
    generation = 0
    timer: threading.Timer | None = None

    def _settle(timer_generation: int) -> None:
        with lock:
            if timer_generation != generation:
                return
            is_settled.set()
        _trust_reading()

    def _cancel_timer() -> None:
        nonlocal timer
        if timer is not None:
            timer.cancel()
            timer = None

    @store.autorun(lambda state: state.rgb_ring.is_lit)
    def _on_lit_change(is_lit: bool | None) -> None:  # noqa: FBT001
        nonlocal generation, timer
        with lock:
            generation += 1
            _cancel_timer()
            is_settled.clear()
            if is_lit is False:
                timer = threading.Timer(
                    DARK_SETTLE_SECONDS,
                    _settle,
                    args=(generation,),
                )
                timer.daemon = True
                timer.start()

    @store.autorun(room_lux)
    def _on_reading(_: float | None) -> None:
        if is_settled.is_set():
            _trust_reading()

    def _stop_timer() -> None:
        nonlocal generation
        with lock:
            generation += 1
            _cancel_timer()
            is_settled.clear()

    return [
        _start_watch_task(on_reconnect=on_reconnect),
        _stop_timer,
        _on_lit_change.unsubscribe,
        _on_reading.unsubscribe,
    ]
