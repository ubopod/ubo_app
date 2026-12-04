"""Decide the LED ring brightness from the mode, the room light and the time."""

from __future__ import annotations

import math
from datetime import datetime, time

from ubo_app.store.services.rgb_ring import MAX_BRIGHTNESS, RgbRingBrightnessMode

# In a dark room: maps to MIN_PWM, the dimmest the hardware can show.
DARK_ROOM_BRIGHTNESS = 0.02
DARK_ROOM_LUX = 1.0
BRIGHT_ROOM_LUX = 300.0

NIGHT_START = time(0, 0)
NIGHT_END = time(7, 0)
NIGHT_BRIGHTNESS_CAP = 0.3

# Auto brightness snaps to these so 1 Hz sensor noise doesn't resend commands.
AUTO_LEVELS = (0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0)

# Levels above are *perceived* brightness; the LEDs' PWM is linear and the eye
# isn't, so 10% PWM looks like ~35%. `to_pwm` applies the usual gamma to turn a
# perceived level into the duty cycle the daemon multiplies colors by.
GAMMA = 2.2
# The daemon drives 8-bit channels, so 1/255 is the dimmest step that lights.
MIN_PWM = round(1 / 255, 4)


def _is_night(clock: str) -> bool:
    """Tell whether ``clock`` ("HH:MM", device-local) is in the night window.

    The clock is empty until the localization service publishes it; fall back
    to the host's local time then.
    """
    try:
        now = datetime.strptime(clock, '%H:%M').time()  # noqa: DTZ007
    except ValueError:
        now = datetime.now().astimezone().time()
    return NIGHT_START <= now < NIGHT_END


def _lux_to_brightness(lux: float) -> float:
    """Map lux to brightness on a log scale, snapped to ``AUTO_LEVELS``."""
    if lux <= DARK_ROOM_LUX:
        return DARK_ROOM_BRIGHTNESS
    if lux >= BRIGHT_ROOM_LUX:
        return MAX_BRIGHTNESS
    ratio = math.log(lux / DARK_ROOM_LUX) / math.log(BRIGHT_ROOM_LUX / DARK_ROOM_LUX)
    raw = DARK_ROOM_BRIGHTNESS + ratio * (MAX_BRIGHTNESS - DARK_ROOM_BRIGHTNESS)
    return max(level for level in AUTO_LEVELS if level <= raw)


def to_pwm(level: float) -> float:
    """Map a perceived brightness level (0-1] to the LED duty cycle (0-1]."""
    return max(MIN_PWM, round(level**GAMMA, 4))


def effective_brightness(
    *,
    mode: RgbRingBrightnessMode,
    manual_brightness: float,
    lux: float | None,
    clock: str,
) -> float:
    """Return the perceived brightness level the ring should run at.

    Pass the result through ``to_pwm`` before sending it to the daemon.

    ``lux`` is ``None`` when there is no working light sensor; the time of day
    alone decides then.
    """
    if mode == RgbRingBrightnessMode.DEFAULT:
        return MAX_BRIGHTNESS
    if mode == RgbRingBrightnessMode.MANUAL:
        return manual_brightness

    brightness = MAX_BRIGHTNESS if lux is None else _lux_to_brightness(lux)
    if _is_night(clock):
        brightness = min(brightness, NIGHT_BRIGHTNESS_CAP)
    return brightness
