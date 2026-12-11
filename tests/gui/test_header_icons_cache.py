"""Tests that Kivy view renderers skip rebuilding unchanged header icons."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from ubo_bindings.ubo.v1 import StatusIconData

_GUI_ROOT = str(Path(__file__).resolve().parents[2] / 'ubo_app' / 'gui')
if _GUI_ROOT not in sys.path:
    sys.path.insert(0, _GUI_ROOT)

from ubo_app.gui.ubo_gui_client.view_renderer import (  # noqa: E402
    ViewRenderer as GuiViewRenderer,
)
from ubo_app.menu_app.view_renderer import (  # noqa: E402
    ViewRenderer as MenuViewRenderer,
)


class _FakeLayout:
    def __init__(self) -> None:
        self.clear_calls = 0
        self.widgets: list[object] = []
        self.padding: tuple[float, ...] = ()

    def clear_widgets(self) -> None:
        self.clear_calls += 1
        self.widgets.clear()

    def add_widget(self, widget: object) -> None:
        self.widgets.append(widget)


def _make_renderer(renderer_cls: type) -> tuple[Any, _FakeLayout, SimpleNamespace]:
    layout = _FakeLayout()
    sign = object()
    header_content = SimpleNamespace(children=[])
    renderer = cast('Any', object.__new__(renderer_cls))
    renderer.app = SimpleNamespace(
        header_icons_layout=layout,
        header_content=header_content,
        recording_sign=sign,
        replaying_sign=object(),
    )
    return renderer, layout, header_content


def test_gui_and_menu_renderers_cache_unchanged_header_icons() -> None:
    """Identical status-bar ticks must not destroy and recreate header Labels."""
    icons = [StatusIconData(symbol='󰂛', color='#ffffff')]
    for renderer_cls in (GuiViewRenderer, MenuViewRenderer):
        renderer, layout, header_content = _make_renderer(renderer_cls)

        renderer._render_header_icons(icons)  # noqa: SLF001
        renderer._render_header_icons(icons)  # noqa: SLF001
        assert layout.clear_calls == 1
        assert len(layout.widgets) == 1

        # Toggling the recording sign visibility must trigger a padding refresh.
        header_content.children.append(cast('Any', renderer.app).recording_sign)
        renderer._render_header_icons(icons)  # noqa: SLF001
        assert layout.clear_calls == 2
        assert layout.padding[2] > 0

        # Changing the icon symbol/color must rebuild.
        renderer._render_header_icons(  # noqa: SLF001
            [StatusIconData(symbol='󰂚', color='#ffff00')],
        )
        assert layout.clear_calls == 3
