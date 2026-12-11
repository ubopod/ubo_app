"""Settings → Hardware → LED Ring: the brightness mode and the adjust page.

The adjust page is a generic ``status`` render view. Up/Down on a render view
already reach the core as ``ApplicationScrollEvent``; this module turns them
into manual brightness steps while the page is on top, and lights the ring as
a live preview.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from brightness import to_pwm

from ubo_app.store.core.action_registry import register_action
from ubo_app.store.core.types import (
    ApplicationScrollEvent,
    MenuItemData,
    OpenRenderAction,
    RegisterSettingAppAction,
    RenderStackItem,
    SettingsCategory,
    UpdateDynamicMenuAction,
    UpdateRenderPropsAction,
)
from ubo_app.store.core.view_registry import register_path_menu_matcher
from ubo_app.store.main import store
from ubo_app.store.services.rgb_ring import (
    RgbRingBlankAction,
    RgbRingBrightnessMode,
    RgbRingChangeManualBrightnessAction,
    RgbRingSequenceAction,
    RgbRingSetAllAction,
    RgbRingSetBrightnessAction,
    RgbRingSetBrightnessModeAction,
)
from ubo_app.utils.menu_items import build_selection_menu

if TYPE_CHECKING:
    from collections.abc import Callable

    from ubo_app.store.main import RootState

RGB_RING_SETTINGS_MENU_ID = 'rgb_ring:main'
RGB_RING_MODE_MENU_ID = 'rgb_ring:brightness_mode'
BRIGHTNESS_PAGE_STREAM_ID = 'rgb_ring:brightness'
BRIGHTNESS_STEP = 0.1

_SET_MODE_ACTION_PREFIX = 'rgb_ring:set_brightness_mode'
_OPEN_PAGE_ACTION = 'rgb_ring:open_brightness_page'
_ICON = '󰛨'


def _page_text(brightness: float) -> str:
    # ASCII only: LVGL's Montserrat font does not include Unicode arrow glyphs.
    return f'{round(brightness * 100)}%\nUp / Down to adjust'


def _preview(level: float) -> None:
    """Light the whole ring at ``level``, in one command so nothing races it."""
    store.dispatch(
        RgbRingSequenceAction(
            sequence=[
                RgbRingSetBrightnessAction(brightness=to_pwm(level)),
                RgbRingSetAllAction(color=(255, 255, 255)),
            ],
        ),
    )


@store.with_state(lambda state: state.rgb_ring.manual_brightness)
def _open_brightness_page(manual_brightness: float) -> None:
    store.dispatch(
        OpenRenderAction(
            kind='status',
            title='LED Brightness',
            props={'icon': _ICON, 'text': _page_text(manual_brightness)},
            stream_id=BRIGHTNESS_PAGE_STREAM_ID,
        ),
    )


def _is_page_on_top(state: RootState) -> bool:
    stack = state.main.stack
    return (
        bool(stack)
        and isinstance(stack[-1], RenderStackItem)
        and stack[-1].stream_id == BRIGHTNESS_PAGE_STREAM_ID
    )


def _is_page_open(state: RootState) -> bool:
    return any(
        isinstance(item, RenderStackItem)
        and item.stream_id == BRIGHTNESS_PAGE_STREAM_ID
        for item in state.main.stack
    )


@store.with_state(_is_page_on_top)
def _step(is_on_top: bool, direction: str) -> None:  # noqa: FBT001
    if not is_on_top:
        return
    amount = BRIGHTNESS_STEP if direction == 'up' else -BRIGHTNESS_STEP
    store.dispatch(RgbRingChangeManualBrightnessAction(amount=amount))


def _handle_scroll(event: ApplicationScrollEvent) -> None:
    _step(event.direction)


def _register_action_handlers() -> None:
    for mode in RgbRingBrightnessMode:

        def _make_handler(target: RgbRingBrightnessMode) -> Callable[[], None]:
            def _handler() -> None:
                store.dispatch(RgbRingSetBrightnessModeAction(mode=target))

            return _handler

        register_action(
            f'{_SET_MODE_ACTION_PREFIX}:{mode.value}',
            _make_handler(mode),
            allow_reregister=True,
        )

    register_action(_OPEN_PAGE_ACTION, _open_brightness_page, allow_reregister=True)


def _build_main_menu(mode: RgbRingBrightnessMode) -> None:
    store.dispatch(
        UpdateDynamicMenuAction(
            menu_id=RGB_RING_SETTINGS_MENU_ID,
            title='LED Ring',
            items=(
                MenuItemData(
                    key='brightness_mode',
                    label=f'Brightness: {mode.get_label()}',
                    icon=_ICON,
                    action_id='menu:select:brightness_mode',
                ),
                MenuItemData(
                    key='adjust_brightness',
                    label='Adjust brightness',
                    icon=_ICON,
                    action_id=_OPEN_PAGE_ACTION,
                ),
            ),
            placeholder='',
        ),
    )


def _build_mode_menu(mode: RgbRingBrightnessMode) -> None:
    build_selection_menu(
        options=tuple(
            (
                option.value,
                option.get_label(),
                f'{_SET_MODE_ACTION_PREFIX}:{option.value}',
            )
            for option in RgbRingBrightnessMode
        ),
        selected_key=mode.value,
        menu_id=RGB_RING_MODE_MENU_ID,
        title='LED Brightness',
        heading='LED Ring Brightness',
        sub_heading='Auto follows room light and dims at night',
    )


def _rebuild_menus(mode: RgbRingBrightnessMode) -> None:
    _build_main_menu(mode)
    _build_mode_menu(mode)


def register_menu(
    current_brightness: Callable[[], float],
) -> list[Callable[[], None]]:
    """Register the LED Ring settings app, its menus and the adjust page.

    ``current_brightness`` returns the duty cycle the ring runs at outside the
    page; it is restored when the page closes, since the preview overrode it.
    """

    def _path_matcher(path: tuple[str, ...]) -> str | None:
        # Match: ('main', 'settings', <category>, 'rgb_ring:'[, 'brightness_mode'])
        if len(path) >= 4 and path[3] == 'rgb_ring:':  # noqa: PLR2004
            if len(path) == 4:  # noqa: PLR2004
                return RGB_RING_SETTINGS_MENU_ID
            if len(path) == 5 and path[4] == 'brightness_mode':  # noqa: PLR2004
                return RGB_RING_MODE_MENU_ID
        return None

    unregister_matcher = register_path_menu_matcher('rgb_ring:settings', _path_matcher)
    _register_action_handlers()

    store.dispatch(
        RegisterSettingAppAction(
            category=SettingsCategory.HARDWARE,
            priority=30,
            label='LED Ring',
            icon=_ICON,
        ),
    )

    rebuild_menus = store.autorun(lambda state: state.rgb_ring.brightness_mode)(
        _rebuild_menus,
    )

    was_open = False

    @store.autorun(
        lambda state: (_is_page_open(state), state.rgb_ring.manual_brightness),
    )
    def _sync_page(page: tuple[bool, float]) -> None:
        """Track the page: show and preview the level, restore the ring on close."""
        nonlocal was_open
        is_open, manual_brightness = page
        if is_open:
            store.dispatch(
                UpdateRenderPropsAction(
                    stream_id=BRIGHTNESS_PAGE_STREAM_ID,
                    props={'text': _page_text(manual_brightness)},
                ),
            )
            _preview(manual_brightness)
        elif was_open:
            store.dispatch(
                RgbRingSequenceAction(
                    sequence=[
                        RgbRingSetBrightnessAction(brightness=current_brightness()),
                        RgbRingBlankAction(),
                    ],
                ),
            )
        was_open = is_open

    return [
        rebuild_menus.unsubscribe,
        _sync_page.unsubscribe,
        unregister_matcher,
        store.subscribe_event(ApplicationScrollEvent, _handle_scroll),
    ]
