# ruff: noqa: D100, D103
from __future__ import annotations

from dataclasses import replace

from redux import (
    CompleteReducerResult,
    InitAction,
    InitializationActionError,
    ReducerResult,
)

from ubo_app.store.services.rgb_ring import (
    MAX_BRIGHTNESS,
    MIN_MANUAL_BRIGHTNESS,
    RgbRingAction,
    RgbRingBrightnessMode,
    RgbRingChangeManualBrightnessAction,
    RgbRingCommandAction,
    RgbRingCommandEvent,
    RgbRingSetAmbientLuxAction,
    RgbRingSetBrightnessModeAction,
    RgbRingSetIsBusyAction,
    RgbRingSetIsLitAction,
    RgbRingState,
)

Action = InitAction | RgbRingAction


def reducer(
    state: RgbRingState | None,
    action: Action,
) -> ReducerResult[RgbRingState, Action, RgbRingCommandEvent]:
    if state is None:
        if isinstance(action, InitAction):
            return RgbRingState(is_busy=False)
        raise InitializationActionError(action)

    match action:
        case RgbRingSetIsBusyAction():
            return replace(
                state,
                is_busy=action.is_busy,
            )

        case RgbRingSetIsLitAction():
            return replace(state, is_lit=action.is_lit)

        case RgbRingSetAmbientLuxAction():
            return replace(state, ambient_lux=action.lux)

        case RgbRingSetBrightnessModeAction():
            return replace(state, brightness_mode=action.mode)

        case RgbRingChangeManualBrightnessAction():
            brightness = round(state.manual_brightness + action.amount, 1)
            return replace(
                state,
                brightness_mode=RgbRingBrightnessMode.MANUAL,
                manual_brightness=min(
                    MAX_BRIGHTNESS,
                    max(MIN_MANUAL_BRIGHTNESS, brightness),
                ),
            )

        case RgbRingCommandAction():
            command = action.as_command()
            if not command:
                return state
            return CompleteReducerResult(
                state=state,
                events=[RgbRingCommandEvent(command=command.split())],
            )

        case _:
            return state
