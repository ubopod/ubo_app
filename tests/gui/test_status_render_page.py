"""Tests for ``StatusRenderPage._fit_text`` layout budget calculation."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    import pytest

_GUI_ROOT = str(Path(__file__).resolve().parents[2] / 'ubo_app' / 'gui')
if _GUI_ROOT not in sys.path:
    sys.path.insert(0, _GUI_ROOT)

from ubo_app.gui.ubo_gui_client.widgets import status as status_module  # noqa: E402


def _fake_page(
    *,
    width: float = 240,
    height: float = 240,
    padding_top: float = 40,
    padding_bottom: float = 20,
    icon: str = '',
    text: str = 'Hello',
    icon_size: int = 56,
    text_font_size: int = 32,
) -> SimpleNamespace:
    return SimpleNamespace(
        width=width,
        height=height,
        padding_top=padding_top,
        padding_bottom=padding_bottom,
        icon=icon,
        text=text,
        icon_size=icon_size,
        text_font_size=text_font_size,
        fitted_text_font_size=32,
    )


def test_fit_text_accounts_for_all_three_boxlayout_spacing_gaps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Four children in ``status.kv`` consume ``3 * dp(10) = 30`` vertical space."""
    monkeypatch.setattr(status_module, 'dp', lambda value: value)

    # Available height with 3 gaps = 240 - 40 - 20 - 30 = 150.
    # Icon takes 50 -> 100 remaining for text.
    # At font_size=32, text height is 110 (would falsely "fit" if only 1 gap
    # were subtracted -> 120 available); at font_size=30, text height is 95.
    def fake_text_height(text: str, font_size: float, _width: float) -> float:
        if text == 'ICON':
            return 50.0
        return 110.0 if font_size >= 32 else 95.0

    monkeypatch.setattr(status_module, '_text_height', fake_text_height)

    page = _fake_page(icon='ICON', text='Long wrapped status text')
    status_module.StatusRenderPage._fit_text(  # noqa: SLF001
        cast('status_module.StatusRenderPage', page),
    )

    assert page.fitted_text_font_size == 30


def test_fit_text_syncs_font_size_when_zero_width_or_empty_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zero-width or empty-text pages must still reflect ``text_font_size``."""
    monkeypatch.setattr(status_module, 'dp', lambda value: value)
    calls: list[str] = []
    monkeypatch.setattr(
        status_module,
        '_text_height',
        lambda text, *_args: (calls.append(text), 10.0)[1],
    )

    zero_width = _fake_page(width=0, text='Hi', text_font_size=24)
    status_module.StatusRenderPage._fit_text(  # noqa: SLF001
        cast('status_module.StatusRenderPage', zero_width),
    )
    assert zero_width.fitted_text_font_size == 24

    empty_text = _fake_page(width=240, text='', text_font_size=22)
    status_module.StatusRenderPage._fit_text(  # noqa: SLF001
        cast('status_module.StatusRenderPage', empty_text),
    )
    assert empty_text.fitted_text_font_size == 22
    assert calls == []
