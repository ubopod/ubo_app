"""Pure matching logic for the armed Vosk grammar.

Kept free of the store and the engines so it can be reasoned about — and tested —
on its own. ``EnginesManager`` composes a grammar from these phrases and routes
each recognition back through :func:`match_recognition`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pattern import PatternError, expand_pattern

from ubo_app.logger import logger
from ubo_app.store.services.speech_recognition import (
    SpeechRecognitionIntent,
    SpeechRecognitionReportIntentDetectionAction,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


def expand_phrases(phrases: Sequence[str]) -> list[str]:
    """Expand each utterance pattern to its concrete phrases (lowercased).

    A malformed pattern falls back to the raw line as a literal so a bad pattern
    can never break recognition for the whole command set.
    """
    expanded: list[str] = []
    for phrase in phrases:
        try:
            expanded.extend(expand_pattern(phrase))
        except PatternError:
            logger.warning(
                'Invalid utterance pattern; using it as a literal phrase',
                extra={'pattern': phrase},
            )
            expanded.append(phrase)
    return [phrase.lower() for phrase in expanded]


def match_recognition(
    text: str,
    intents: Sequence[SpeechRecognitionIntent],
) -> SpeechRecognitionReportIntentDetectionAction | None:
    """Resolve a recognition from the armed grammar to the command it stands for.

    Returns ``None`` when no command matches exactly, which for a grammar-
    constrained engine mostly means ``[unk]`` noise.
    """
    lowered = text.lower()

    if intent := next(
        (intent for intent in intents if lowered in expand_phrases(intent.phrases)),
        None,
    ):
        return SpeechRecognitionReportIntentDetectionAction(intent=intent, text=text)

    return None
