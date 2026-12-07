# ruff: noqa: D100, D101, D102
from __future__ import annotations

from dataclasses import field
from enum import StrEnum
from typing import TypeAlias

from immutable import Immutable
from redux import BaseAction, BaseEvent

from ubo_app.utils.persistent_store import read_from_persistent_store

RgbColorElement: TypeAlias = float | int
RgbColor: TypeAlias = (
    tuple[RgbColorElement, RgbColorElement, RgbColorElement]
    | tuple[RgbColorElement, RgbColorElement, RgbColorElement, RgbColorElement]
)


class RgbRingAction(BaseAction): ...


class RgbRingEvent(BaseEvent): ...


class RgbRingSetIsBusyAction(RgbRingAction):
    is_busy: bool | None = None


class RgbRingCommandAction(RgbRingAction):
    def as_command(self) -> str:
        return ''


class RgbRingWaitableCommandAction(RgbRingCommandAction):
    wait: int = 100

    def as_command(self) -> str:
        return f'{super().as_command()} {self.wait}'


class RgbRingColorfulCommandAction(RgbRingCommandAction):
    color: RgbColor = (255, 255, 255)

    def as_command(self) -> str:
        return f'{super().as_command()} {self.color[0]} {self.color[1]} {self.color[2]}'


class RgbRingSetEnabledAction(RgbRingCommandAction):
    enabled: bool = True

    def as_command(self) -> str:
        if self.enabled:
            return 'set_enabled'
        return 'set_disabled'


class RgbRingSetAllAction(RgbRingColorfulCommandAction):
    def as_command(self) -> str:
        return f'set_all{super().as_command()}'


class RgbRingSetBrightnessAction(RgbRingCommandAction):
    brightness: float = 0.5

    def as_command(self) -> str:
        if 0 <= self.brightness <= 1:
            return f'set_brightness {self.brightness}'
        msg = f'Invalid brightness value: {self.brightness}. Must be between 0 and 1.'
        raise ValueError(msg)


class RgbRingBlankAction(RgbRingCommandAction):
    def as_command(self) -> str:
        return 'blank'


class RgbRingRainbowAction(RgbRingWaitableCommandAction):
    wait: int = 1
    rounds: int

    def as_command(self) -> str:
        return f'rainbow {self.rounds}{super().as_command()}'


class RgbRingProgressWheelStepAction(RgbRingColorfulCommandAction):
    def as_command(self) -> str:
        return f'progress_wheel_step{super().as_command()}'


class RgbRingPulseAction(RgbRingWaitableCommandAction, RgbRingColorfulCommandAction):
    repetitions: int = 5

    def as_command(self) -> str:
        return f'pulse{super().as_command()} {self.repetitions}'


class RgbRingBlinkAction(RgbRingWaitableCommandAction, RgbRingColorfulCommandAction):
    repetitions: int = 5

    def as_command(self) -> str:
        return f'blink{super().as_command()} {self.repetitions}'


class RgbRingSpinningWheelAction(
    RgbRingWaitableCommandAction,
    RgbRingColorfulCommandAction,
):
    length: int = 5
    repetitions: int = 5

    def as_command(self) -> str:
        return f'spinning_wheel{super().as_command()} {self.length} {self.repetitions}'


class RgbRingProgressWheelAction(RgbRingColorfulCommandAction):
    percentage: float = 0.5

    def as_command(self) -> str:
        return f'progress_wheel{super().as_command()} {self.percentage}'


class RgbRingFillUptoAction(RgbRingWaitableCommandAction, RgbRingColorfulCommandAction):
    percentage: float = 0.5

    def as_command(self) -> str:
        return f'fill_upto{super().as_command()} {self.percentage}'


class RgbRingFillDownfromAction(
    RgbRingWaitableCommandAction,
    RgbRingColorfulCommandAction,
):
    percentage: float = 0.5

    def as_command(self) -> str:
        return f'fill_downfrom{super().as_command()} {self.percentage}'


class RgbRingSequenceAction(RgbRingCommandAction):
    sequence: list[RgbRingCommandAction]

    def as_command(self) -> str:
        return ' | '.join(command.as_command() for command in self.sequence)


class RgbRingBrightnessMode(StrEnum):
    """How the ring's brightness is decided."""

    DEFAULT = 'default'
    AUTO = 'auto'
    MANUAL = 'manual'

    def get_label(self) -> str:
        """Return the user-facing label for this mode."""
        return {
            RgbRingBrightnessMode.DEFAULT: 'Default',
            RgbRingBrightnessMode.AUTO: 'Auto',
            RgbRingBrightnessMode.MANUAL: 'Manual',
        }[self]


class RgbRingSetBrightnessModeAction(RgbRingAction):
    mode: RgbRingBrightnessMode


class RgbRingChangeManualBrightnessAction(RgbRingAction):
    """Step the manual brightness; adjusting it implies the Manual mode."""

    amount: float


class RgbRingSetIsLitAction(RgbRingAction):
    """Report whether any pixel is lit, as streamed by the LED daemon.

    ``None`` while the stream is down: the ring's state is unknown then.
    """

    is_lit: bool | None


class RgbRingSetAmbientLuxAction(RgbRingAction):
    """Report a lux reading taken while the ring was dark, so it can be trusted."""

    lux: float | None


class RgbRingCommandEvent(RgbRingEvent):
    command: list[str]


MIN_MANUAL_BRIGHTNESS = 0.1
MAX_BRIGHTNESS = 1.0


def _parse_brightness_mode(value: str) -> RgbRingBrightnessMode:
    try:
        return RgbRingBrightnessMode(value)
    except ValueError:
        return RgbRingBrightnessMode.DEFAULT


class RgbRingState(Immutable):
    is_busy: bool
    brightness_mode: RgbRingBrightnessMode = field(
        default_factory=lambda: read_from_persistent_store(
            'rgb_ring:brightness_mode',
            default=RgbRingBrightnessMode.DEFAULT,
            mapper=_parse_brightness_mode,
        ),
    )
    # The ring sits next to the light sensor and lights it up, so Auto mode
    # only uses readings taken while the ring was dark. Not persisted: the room
    # may have changed since the last boot.
    ambient_lux: float | None = None
    # Whether any pixel is lit, as the LED daemon reports it; `None` until it
    # does. A reading is only trusted after the ring has been dark for a while.
    is_lit: bool | None = None
    manual_brightness: float = field(
        default_factory=lambda: read_from_persistent_store(
            'rgb_ring:manual_brightness',
            default=MAX_BRIGHTNESS,
            output_type=float,
        ),
    )
