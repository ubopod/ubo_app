# ruff: noqa: D100, D103
from __future__ import annotations

from typing import TYPE_CHECKING

from ambient import register_ambient_light
from brightness import effective_brightness, to_pwm
from menu import register_menu

from ubo_app.store.main import store
from ubo_app.store.services.rgb_ring import (
    RgbRingCommandEvent,
    RgbRingPulseAction,
    RgbRingSetBrightnessAction,
)
from ubo_app.utils.eeprom import get_eeprom_data
from ubo_app.utils.persistent_store import register_persistent_store
from ubo_app.utils.server import send_command

if TYPE_CHECKING:
    from ubo_app.store.main import RootState
    from ubo_app.utils.types import Subscriptions


def _brightness(state: RootState) -> float:
    """Return the duty cycle the ring should run at."""
    localization = getattr(state, 'localization', None)
    level = effective_brightness(
        mode=state.rgb_ring.brightness_mode,
        manual_brightness=state.rgb_ring.manual_brightness,
        lux=state.rgb_ring.ambient_lux,
        clock=localization.clock if localization else '',
    )
    return to_pwm(level)


def init_service() -> Subscriptions:
    eeprom_data = get_eeprom_data()

    if (led := eeprom_data.get('led')) is None or led.get('model') != 'neopixel':
        return []

    async def handle_rgb_ring_command(event: RgbRingCommandEvent) -> None:
        await send_command('led', *event.command)

    unsubscribe_commands = store.subscribe_event(
        RgbRingCommandEvent,
        handle_rgb_ring_command,
    )

    # The selector is the computed level itself, so the ring is only told when
    # it actually changes; the first run re-applies it at boot, since the LED
    # daemon forgets it on restart.
    @store.autorun(_brightness)
    def _apply_brightness(brightness: float) -> None:
        store.dispatch(RgbRingSetBrightnessAction(brightness=brightness))

    unsubscribe_brightness_mode = register_persistent_store(
        'rgb_ring:brightness_mode',
        lambda state: state.rgb_ring.brightness_mode,
    )
    unsubscribe_manual_brightness = register_persistent_store(
        'rgb_ring:manual_brightness',
        lambda state: state.rgb_ring.manual_brightness,
    )

    @store.with_state(_brightness)
    def _current_brightness(brightness: float) -> float:
        return brightness

    menu_subscriptions = register_menu(_current_brightness)

    ambient_light_subscriptions = register_ambient_light(
        on_reconnect=lambda: store.dispatch(
            RgbRingSetBrightnessAction(brightness=_current_brightness()),
        ),
    )

    store.dispatch(RgbRingPulseAction(repetitions=2, wait=180))

    return [
        unsubscribe_commands,
        _apply_brightness.unsubscribe,
        unsubscribe_brightness_mode,
        unsubscribe_manual_brightness,
        *menu_subscriptions,
        *ambient_light_subscriptions,
    ]
