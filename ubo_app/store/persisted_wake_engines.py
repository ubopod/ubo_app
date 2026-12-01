"""Shape of the persisted wake-engine settings.

Kept out of ``ubo_app/store/services/`` on purpose: the proto generator turns every
class it finds there into a public RPC message.
"""

from __future__ import annotations

from typing import NotRequired, TypedDict


class PersistedWakeTrigger(TypedDict):
    """One wake-word trigger."""

    id: str
    label: str
    mode: str
    value: str
    # Absent from triggers persisted before per-trigger sensitivity existed.
    sensitivity: NotRequired[float]


class PersistedWakeEngine(TypedDict):
    """One wake-word engine and its triggers."""

    engine: str
    enabled: bool
    triggers: list[PersistedWakeTrigger]
