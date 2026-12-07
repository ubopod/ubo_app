"""Status render page widget."""

from __future__ import annotations

import pathlib

from kivy.core.text import Label as CoreLabel
from kivy.lang.builder import Builder
from kivy.metrics import dp
from kivy.properties import NumericProperty, StringProperty

from ubo_gui_client.gui_utils import UboPageWidget

HORIZONTAL_PADDING = 20
SPACING = 10
# Four children in status.kv's vertical BoxLayout ([Widget, icon, text, Widget])
# always create 3 spacing gaps, even when the icon label has height 0.
SPACING_GAPS = 3
MIN_TEXT_FONT_SIZE = 16
FONT_SIZE_STEP = 2


def _text_height(text: str, font_size: float, width: float) -> float:
    label = CoreLabel(text=text, font_size=font_size, text_size=(width, None))
    label.refresh()
    return label.texture.size[1] if label.texture else 0


class StatusRenderPage(UboPageWidget):
    """Generic centered status page: an optional icon above a text."""

    icon: str = StringProperty()
    text: str = StringProperty()
    icon_size: int = NumericProperty(56)
    text_font_size: int = NumericProperty(32)
    # `text_font_size`, stepped down until the icon and the text fit the page,
    # so a long text wraps without pushing the icon off screen.
    fitted_text_font_size: int = NumericProperty(32)

    def __init__(self: StatusRenderPage, **kwargs: object) -> None:
        """Refit the text whenever its content or the available space changes."""
        super().__init__(**kwargs)
        self.bind(
            size=self._fit_text,
            text=self._fit_text,
            icon=self._fit_text,
            icon_size=self._fit_text,
            text_font_size=self._fit_text,
            padding_top=self._fit_text,
            padding_bottom=self._fit_text,
        )
        self._fit_text()

    def _fit_text(self: StatusRenderPage, *_: object) -> None:
        width = self.width - 2 * dp(HORIZONTAL_PADDING)
        if width <= 0 or not self.text:
            self.fitted_text_font_size = self.text_font_size
            return
        available = (
            self.height
            - self.padding_top
            - self.padding_bottom
            - SPACING_GAPS * dp(SPACING)
        )
        if self.icon:
            available -= _text_height(self.icon, dp(self.icon_size), width)
        size = self.text_font_size
        while (
            size > MIN_TEXT_FONT_SIZE
            and _text_height(self.text, dp(size), width) > available
        ):
            size -= FONT_SIZE_STEP
        self.fitted_text_font_size = size


Builder.load_file(
    pathlib.Path(__file__).parent.joinpath('status.kv').resolve().as_posix(),
)
