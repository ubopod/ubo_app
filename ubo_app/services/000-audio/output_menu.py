"""Audio settings menus.

Hardware → Audio → Speakers, listing the four outputs plus the toggle that
follows the lineout jack automatically; and Hardware → Audio → Notification
sounds, choosing which chimes may play.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from constants import (
    AUDIO_NOTIFICATION_SOUNDS_MENU_ID,
    AUDIO_OUTPUT_MENU_ID,
    AUDIO_SETTINGS_MENU_ID,
)

from ubo_app.store.core.action_registry import register_action, unregister_action
from ubo_app.store.core.types import (
    MenuItemData,
    RegisterSettingAppAction,
    SettingsCategory,
    UpdateDynamicMenuAction,
)
from ubo_app.store.core.view_registry import register_path_menu_matcher
from ubo_app.store.main import store
from ubo_app.store.services.audio import (
    AudioOutput,
    AudioSelectOutputAction,
    AudioSetLineoutAutoSwitchAction,
    AudioSetNotificationSoundLevelAction,
    NotificationSoundLevel,
)
from ubo_app.utils.menu_items import (
    SELECTED_ITEM_PARAMETERS,
    UNSELECTED_ITEM_PARAMETERS,
    build_selection_menu,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_SELECT_ACTION_PREFIX = 'audio:select_output'
_TOGGLE_AUTO_SWITCH_ACTION = 'audio:toggle_lineout_auto_switch'
_SET_SOUND_LEVEL_ACTION_PREFIX = 'audio:set_notification_sound_level'


def _register_action_handlers() -> list[str]:
    """Register the handlers the menu items dispatch through.

    State cannot carry callables across the gRPC boundary, so items reference
    handlers by `action_id` instead. Returns the registered action IDs for
    teardown.
    """
    action_ids: list[str] = []
    for output in AudioOutput:

        def _make_handler(target: AudioOutput) -> Callable[[], None]:
            def _handler() -> None:
                store.dispatch(AudioSelectOutputAction(output=target))

            return _handler

        action_id = f'{_SELECT_ACTION_PREFIX}:{output.value}'
        register_action(action_id, _make_handler(output), allow_reregister=True)
        action_ids.append(action_id)

    @store.with_state(lambda state: state.audio.is_lineout_auto_switch_enabled)
    def _toggle_auto_switch(is_enabled: bool) -> None:  # noqa: FBT001
        store.dispatch(AudioSetLineoutAutoSwitchAction(is_enabled=not is_enabled))

    register_action(
        _TOGGLE_AUTO_SWITCH_ACTION,
        _toggle_auto_switch,
        allow_reregister=True,
    )
    action_ids.append(_TOGGLE_AUTO_SWITCH_ACTION)

    for level in NotificationSoundLevel:

        def _make_level_handler(
            target: NotificationSoundLevel,
        ) -> Callable[[], None]:
            def _handler() -> None:
                store.dispatch(AudioSetNotificationSoundLevelAction(level=target))

            return _handler

        action_id = f'{_SET_SOUND_LEVEL_ACTION_PREFIX}:{level.value}'
        register_action(action_id, _make_level_handler(level), allow_reregister=True)
        action_ids.append(action_id)

    return action_ids


def _checkbox(*, is_on: bool) -> tuple[str, str | None]:
    """Return the icon and background colour that mark an item on or off."""
    parameters = SELECTED_ITEM_PARAMETERS if is_on else UNSELECTED_ITEM_PARAMETERS
    return parameters['icon'], parameters.get('background_color')


def build_audio_main_menu() -> None:
    """Build the Audio root menu."""
    store.dispatch(
        UpdateDynamicMenuAction(
            menu_id=AUDIO_SETTINGS_MENU_ID,
            title='Audio',
            items=(
                MenuItemData(
                    key='speakers',
                    label='Speakers',
                    icon='󰓃',
                    action_id='menu:select:speakers',
                ),
                MenuItemData(
                    key='notification_sounds',
                    label='Notification sounds',
                    icon='󰂚',
                    action_id='menu:select:notification_sounds',
                ),
            ),
            placeholder='',
        ),
    )


def build_output_menu(selection: tuple[AudioOutput, bool]) -> None:
    """Build the Speakers menu: the four outputs plus the auto-switch toggle."""
    selected_output, is_auto_switch_enabled = selection

    def _output_item(output: AudioOutput) -> MenuItemData:
        icon, background_color = _checkbox(is_on=output == selected_output)
        return MenuItemData(
            key=output.value,
            label=output.get_label(),
            icon=icon,
            action_id=f'{_SELECT_ACTION_PREFIX}:{output.value}',
            background_color=background_color,
        )

    toggle_icon, toggle_background_color = _checkbox(is_on=is_auto_switch_enabled)
    items = (
        *(_output_item(output) for output in AudioOutput),
        MenuItemData(
            key='lineout_auto_switch',
            label='Auto-switch on jack',
            icon=toggle_icon,
            action_id=_TOGGLE_AUTO_SWITCH_ACTION,
            background_color=toggle_background_color,
        ),
    )

    store.dispatch(
        UpdateDynamicMenuAction(
            menu_id=AUDIO_OUTPUT_MENU_ID,
            title='Speakers',
            heading='Audio Output',
            sub_heading='Select where playback is routed',
            items=items,
            placeholder='',
        ),
    )


def build_notification_sounds_menu(selected_level: NotificationSoundLevel) -> None:
    """Build the Notification sounds menu: one item per level."""
    build_selection_menu(
        options=tuple(
            (
                level.value,
                level.get_label(),
                f'{_SET_SOUND_LEVEL_ACTION_PREFIX}:{level.value}',
            )
            for level in NotificationSoundLevel
        ),
        selected_key=selected_level.value,
        menu_id=AUDIO_NOTIFICATION_SOUNDS_MENU_ID,
        title='Notification sounds',
        heading='Notification Sounds',
        sub_heading='Startup, volume and power chimes always play',
    )


def register_output_menu() -> Callable[[], None]:
    """Register the Audio settings app and its menus.

    Returns a callable that tears down both the path matcher and the menu
    autorun, so restarting the service does not leave either behind.
    """

    def _audio_path_matcher(path: tuple[str, ...]) -> str | None:
        # Match: ('main', 'settings', <category>, 'audio:'
        #         [, 'speakers' | 'notification_sounds'])
        if len(path) >= 4 and path[3] == 'audio:':  # noqa: PLR2004
            if len(path) == 4:  # noqa: PLR2004
                return AUDIO_SETTINGS_MENU_ID
            if len(path) == 5 and path[4] == 'speakers':  # noqa: PLR2004
                return AUDIO_OUTPUT_MENU_ID
            if len(path) == 5 and path[4] == 'notification_sounds':  # noqa: PLR2004
                return AUDIO_NOTIFICATION_SOUNDS_MENU_ID
        return None

    unregister_matcher = register_path_menu_matcher(
        'audio:settings',
        _audio_path_matcher,
    )

    store.dispatch(
        RegisterSettingAppAction(
            category=SettingsCategory.HARDWARE,
            priority=20,
            label='Audio',
            icon='󰕾',
        ),
    )

    registered_action_ids = _register_action_handlers()
    build_audio_main_menu()

    # Rebuilt whenever the selection or the toggle changes, so the checkmarks
    # follow an automatic switch as well as a manual one.
    rebuild_on_change = store.autorun(
        lambda state: (
            state.audio.selected_output,
            state.audio.is_lineout_auto_switch_enabled,
        ),
    )(build_output_menu)
    rebuild_sound_level_menu = store.autorun(
        lambda state: state.audio.notification_sound_level,
    )(build_notification_sounds_menu)

    def unregister() -> None:
        rebuild_on_change.unsubscribe()
        rebuild_sound_level_menu.unsubscribe()
        unregister_matcher()
        for action_id in registered_action_ids:
            unregister_action(action_id)

    return unregister
