"""Guard against services discarding ``register_persistent_store`` unsubscribes."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SERVICES_ROOT = Path(__file__).parents[2] / 'ubo_app/services'


@pytest.mark.parametrize(
    'relative_path',
    [
        '000-audio/setup.py',
        '040-rgb-ring/setup.py',
        '090-speech-recognition/setup.py',
    ],
)
def test_register_persistent_store_return_values_are_not_discarded(
    relative_path: str,
) -> None:
    """Every ``register_persistent_store`` call must retain its unsubscribe handle."""
    source = (SERVICES_ROOT / relative_path).read_text(encoding='utf-8')
    tree = ast.parse(source, filename=relative_path)

    discarded = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == 'register_persistent_store'
    ]
    assert discarded == [], (
        f'{relative_path} discards register_persistent_store() at lines {discarded}'
    )
