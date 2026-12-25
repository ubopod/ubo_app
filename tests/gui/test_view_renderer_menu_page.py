"""The page on screen must be the page the core resolves button presses against.

The core keeps a menu's page while something else covers it (a render page such
as an app's logs, or a notification). Coming back, the renderer rebuilds the
menu; when it rebuilt it on page 0, "Stop" was on screen while the button under
it opened "Logs". Driven through the real menu widget, because it clamps the
page index itself.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import ubo_gui
from kivy.clock import Clock
from ubo_bindings.ubo.v1 import (
    MenuItemData,
    MenuViewData,
    MenuViewDataItems,
    MenuViewDataItemsItem,
)
from ubo_gui.menu.types import HeadlessMenu
from ubo_gui.page import PageWidget

_GUI_ROOT = str(Path(__file__).resolve().parents[2] / 'ubo_app' / 'gui')
if _GUI_ROOT not in sys.path:
    sys.path.insert(0, _GUI_ROOT)

from ubo_app.gui.ubo_gui_client.menu_central import (  # noqa: E402
    MenuWidgetWithHomePage,
)
from ubo_app.gui.ubo_gui_client.view_renderer import ViewRenderer  # noqa: E402

LABELS = ('Stop', 'Instructions', 'Update', 'Logs')


@pytest.fixture
def renderer() -> ViewRenderer:
    """Build a renderer around the real menu widget, at the home page."""
    ubo_gui.setup()
    widget = MenuWidgetWithHomePage(render_surroundings=True)
    widget.set_root_menu(HeadlessMenu(title='Home', items=[]))
    instance = ViewRenderer(widget, MagicMock(), MagicMock())
    instance._current_view_type = 'home'  # noqa: SLF001
    return instance


def _show_page(renderer: ViewRenderer, page_index: int) -> list[str | None]:
    """Render the app menu on a page and return the labels beside the buttons."""
    renderer._render_menu_view(  # noqa: SLF001
        MenuViewData(
            title='Docker',
            heading='Home Assistant',
            sub_heading='Application is running',
            items=MenuViewDataItems(
                items=[
                    MenuViewDataItemsItem(items=MenuItemData(key=label, label=label))
                    for label in LABELS
                ],
            ),
            page_index=page_index,
            total_pages=2,
            stack_depth=4,
        ),
    )
    for _ in range(3):
        Clock.tick()
    screen = renderer.menu_widget.current_screen
    assert screen is not None
    return [getattr(screen.get_item(index), 'label', None) for index in range(3)]


FIRST_PAGE = [None, None, 'Stop']
SECOND_PAGE = ['Instructions', 'Update', 'Logs']


def test_menu_returns_on_the_page_it_was_left_on(renderer: ViewRenderer) -> None:
    """Closing whatever covered page 2 shows page 2 again, not page 1."""
    assert _show_page(renderer, 0) == FIRST_PAGE
    assert _show_page(renderer, 1) == SECOND_PAGE

    renderer.menu_widget.replace_top_with_application(PageWidget())
    renderer._current_view_type = 'notification'  # noqa: SLF001

    assert _show_page(renderer, 1) == SECOND_PAGE
    assert _show_page(renderer, 0) == FIRST_PAGE


def test_menu_opened_from_home_honors_the_page(renderer: ViewRenderer) -> None:
    """A push and a scroll can reach the client as a single view update."""
    assert _show_page(renderer, 1) == SECOND_PAGE
