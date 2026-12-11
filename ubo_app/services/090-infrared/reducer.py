"""Reducer for infrared actions."""

from __future__ import annotations

from dataclasses import replace

from redux import (
    CompleteReducerResult,
    InitAction,
    InitializationActionError,
    ReducerResult,
)

from ubo_app.logger import logger
from ubo_app.store.services.infrared import (
    InfraredAction,
    InfraredAddDeviceAction,
    InfraredBoundActionTriggeredEvent,
    InfraredDevice,
    InfraredDeviceRegistrationCompleteEvent,
    InfraredDeviceRegistrationStartedEvent,
    InfraredHandleReceivedCodeAction,
    InfraredRegisterDeviceAction,
    InfraredRemoveDeviceAction,
    InfraredSendCodeAction,
    InfraredSendCodeEvent,
    InfraredSetIsRegisteringDeviceAction,
    InfraredSetShouldPropagateAction,
    InfraredSetShouldReceiveAction,
    InfraredState,
)
from ubo_app.store.services.keypad import (
    Key,
    KeypadAction,
    KeypadKeyPressAction,
    KeypadKeyReleaseAction,
)
from ubo_app.store.services.rgb_ring import RgbRingBlankAction, RgbRingBlinkAction

REGISTRATION_REPEAT_COUNT = 5

KeyActionType = type[KeypadKeyPressAction] | type[KeypadKeyReleaseAction]

KEY_TO_INFRARED_CODES: dict[KeyActionType, dict[Key, tuple[str, str]]] = {
    KeypadKeyPressAction: {
        Key.L1: ('necx', '0xbf10'),
        Key.L2: ('necx', '0xbf11'),
        Key.L3: ('necx', '0xbf12'),
        Key.UP: ('necx', '0xbf05'),
        Key.DOWN: ('necx', '0xbf0d'),
        Key.BACK: ('necx', '0x1a'),
        Key.HOME: ('necx', '0x1c'),
    },
    KeypadKeyReleaseAction: {
        Key.L1: ('necx', '0x7076d'),
        Key.L2: ('necx', '0x70716'),
        Key.L3: ('necx', '0x70716'),
        Key.UP: ('necx', '0xbf06'),
        Key.DOWN: ('necx', '0x00feb05f'),
        Key.BACK: ('necx', '0xbf0e'),
        Key.HOME: ('necx', '0xbf09'),
    },
}
INFRARED_CODES_TO_KEY: dict[tuple[str, str], tuple[KeyActionType, Key]] = {
    (protocol, scancode): (action_type, key)
    for action_type in KEY_TO_INFRARED_CODES
    for key, (protocol, scancode) in KEY_TO_INFRARED_CODES[action_type].items()
}


def reducer(
    state: InfraredState | None,
    action: InfraredAction | KeypadAction,
) -> ReducerResult[
    InfraredState,
    InfraredAction
    | KeypadKeyPressAction
    | KeypadKeyReleaseAction
    | RgbRingBlinkAction
    | RgbRingBlankAction,
    InfraredSendCodeEvent
    | InfraredDeviceRegistrationStartedEvent
    | InfraredDeviceRegistrationCompleteEvent
    | InfraredBoundActionTriggeredEvent,
]:
    """Reducer for infrared actions."""
    if state is None:
        if isinstance(action, InitAction):
            return InfraredState()

        raise InitializationActionError(action)

    match action:
        case InfraredSendCodeAction():
            logger.info(
                'Sending infrared code',
                extra={
                    'protocol': action.protocol,
                    'scancode': action.scancode,
                },
            )
            return CompleteReducerResult(
                state=state,
                actions=[
                    RgbRingBlinkAction(
                        color=(0, 255, 0),
                        repetitions=1,
                        wait=200,
                    ),
                ],
                events=[
                    InfraredSendCodeEvent(
                        protocol=action.protocol,
                        scancode=action.scancode,
                    ),
                ],
            )

        case InfraredSetShouldPropagateAction():
            return replace(
                state,
                should_propagate_keypad_actions=action.should_propagate,
            )

        case InfraredSetShouldReceiveAction():
            return replace(state, should_receive_keypad_actions=action.should_receive)

        case InfraredRegisterDeviceAction():
            extra_actions: list[
                InfraredAction
                | KeypadKeyPressAction
                | KeypadKeyReleaseAction
                | RgbRingBlinkAction
                | RgbRingBlankAction
            ] = [
                RgbRingBlinkAction(
                    color=(0, 255, 0),
                    repetitions=1000,
                    wait=400,
                ),
            ]
            original_state = state.should_receive_keypad_actions
            if not state.should_receive_keypad_actions:
                extra_actions.append(
                    InfraredSetShouldReceiveAction(should_receive=True),
                )
            return CompleteReducerResult(
                state=replace(
                    state,
                    is_registering_device=True,
                    registration_signal_counts={},
                    original_should_receive_keypad_actions=original_state,
                ),
                actions=extra_actions,
                events=[InfraredDeviceRegistrationStartedEvent()],
            )

        case InfraredSetIsRegisteringDeviceAction():
            restore_action = []
            if not action.is_registering and state.is_registering_device:
                original_state = state.original_should_receive_keypad_actions
                if original_state is not None:
                    restore_action = [
                        InfraredSetShouldReceiveAction(
                            should_receive=original_state,
                        ),
                    ]
            return CompleteReducerResult(
                state=replace(
                    state,
                    is_registering_device=action.is_registering,
                    registration_signal_counts=(
                        {}
                        if not action.is_registering
                        else state.registration_signal_counts
                    ),
                    original_should_receive_keypad_actions=(
                        None
                        if not action.is_registering
                        else state.original_should_receive_keypad_actions
                    ),
                ),
                actions=restore_action,
            )

        case InfraredAddDeviceAction():
            device_key = (action.protocol, action.scancode)
            existing_device = next(
                (
                    device
                    for device in state.registered_devices
                    if (device.protocol, device.scancode) == device_key
                ),
                None,
            )
            new_device = InfraredDevice(
                name=action.name,
                protocol=action.protocol,
                scancode=action.scancode,
                description=action.description,
                bound_action_key=action.bound_action_key,
            )
            if existing_device:
                new_devices = [
                    new_device
                    if (device.protocol, device.scancode) == device_key
                    else device
                    for device in state.registered_devices
                ]
            else:
                new_devices = [*state.registered_devices, new_device]
            # A bound key is useless unless codes are being received; enable
            # receiving so the freshly bound key works immediately (device
            # registration restores the prior flag, which may be off).
            enable_receive = (
                [InfraredSetShouldReceiveAction(should_receive=True)]
                if action.bound_action_key is not None
                and not state.should_receive_keypad_actions
                else []
            )
            return CompleteReducerResult(
                state=replace(state, registered_devices=new_devices),
                actions=enable_receive,
            )

        case InfraredRemoveDeviceAction():
            device_key = (action.protocol, action.scancode)
            new_devices = [
                device
                for device in state.registered_devices
                if (device.protocol, device.scancode) != device_key
            ]
            return replace(
                state,
                registered_devices=new_devices,
            )

        case InfraredHandleReceivedCodeAction() if state.is_registering_device:
            ir_code_key = f'{action.protocol}:{action.scancode}'
            current_count = state.registration_signal_counts.get(ir_code_key, 0)
            new_count = current_count + 1

            new_counts = {**state.registration_signal_counts, ir_code_key: new_count}

            logger.info(
                'Device registration: Signal received',
                extra={
                    'protocol': action.protocol,
                    'scancode': action.scancode,
                    'repetition_count': new_count,
                },
            )

            if new_count >= REGISTRATION_REPEAT_COUNT:
                logger.info(
                    'Device registration complete',
                    extra={
                        'protocol': action.protocol,
                        'scancode': action.scancode,
                        'repetition_count': new_count,
                    },
                )
                original_state = state.original_should_receive_keypad_actions
                restore_action = (
                    [InfraredSetShouldReceiveAction(should_receive=original_state)]
                    if original_state is not None
                    else []
                )
                return CompleteReducerResult(
                    state=replace(
                        state,
                        is_registering_device=False,
                        registration_signal_counts={},
                        original_should_receive_keypad_actions=None,
                    ),
                    actions=[
                        RgbRingBlankAction(),
                        *restore_action,
                    ],
                    events=[
                        InfraredDeviceRegistrationCompleteEvent(
                            protocol=action.protocol,
                            scancode=action.scancode,
                        ),
                    ],
                )

            return replace(
                state,
                registration_signal_counts=new_counts,
            )

        case KeypadKeyReleaseAction(key=Key.BACK) if state.is_registering_device:
            logger.info('Device registration: Cancelled by BACK key')
            return CompleteReducerResult(
                state=state,
                actions=[
                    RgbRingBlankAction(),
                    InfraredSetIsRegisteringDeviceAction(is_registering=False),
                ],
            )

        case KeypadKeyReleaseAction(key=Key.HOME) if state.is_registering_device:
            logger.info('Device registration: Cancelled by HOME key')
            return CompleteReducerResult(
                state=state,
                actions=[
                    RgbRingBlankAction(),
                    InfraredSetIsRegisteringDeviceAction(is_registering=False),
                ],
            )

        case KeypadKeyPressAction() | KeypadKeyReleaseAction() if (
            state.should_propagate_keypad_actions
        ):
            return CompleteReducerResult(
                state=state,
                actions=[
                    InfraredSendCodeAction(
                        protocol=KEY_TO_INFRARED_CODES[type(action)][action.key][0],
                        scancode=KEY_TO_INFRARED_CODES[type(action)][action.key][1],
                    ),
                ],
            )

        case InfraredHandleReceivedCodeAction() if state.should_receive_keypad_actions:
            logger.info(
                'Received infrared code: %s, %s',
                action.protocol,
                action.scancode,
            )
            ir_code = (action.protocol, action.scancode)
            # A registered device takes precedence over the built-in keypad
            # defaults: it either fires its bound action or (replay-only, no
            # binding) does nothing — it never falls through to the keypad map.
            device = next(
                (
                    device
                    for device in state.registered_devices
                    if (device.protocol, device.scancode) == ir_code
                ),
                None,
            )
            if device is not None:
                if device.bound_action_key is None:
                    return state
                return CompleteReducerResult(
                    state=state,
                    events=[
                        InfraredBoundActionTriggeredEvent(
                            bound_action_key=device.bound_action_key,
                            protocol=action.protocol,
                            scancode=action.scancode,
                            device_name=device.name,
                        ),
                    ],
                )

            if ir_code not in INFRARED_CODES_TO_KEY:
                return state

            key_action_type, key = INFRARED_CODES_TO_KEY[
                (action.protocol, action.scancode)
            ]

            if key_action_type is KeypadKeyPressAction:
                return CompleteReducerResult(
                    state=state,
                    actions=[
                        KeypadKeyPressAction(key=key, pressed_keys=(key,)),
                    ],
                )
            if key_action_type is KeypadKeyReleaseAction:
                return CompleteReducerResult(
                    state=state,
                    actions=[
                        KeypadKeyReleaseAction(key=key, pressed_keys=()),
                    ],
                )

            return state

        case _:
            return state
