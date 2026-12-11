"""Unit tests for the armed-grammar matching logic (``matching.py``).

The grammar the EnginesManager arms holds the voice shortcuts. These cover how a
recognition is routed back to the shortcut it stands for.

The module lives in a hyphenated service directory, so it is loaded by file path
(mirroring ``test_speech_recognition_commands``).
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVICE_PATH = (
    Path(__file__).resolve().parents[2]
    / 'ubo_app'
    / 'services'
    / '090-speech-recognition'
)


@pytest.fixture
def matching(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Load ``matching`` from the service dir, plus the store types it returns."""
    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    sr = importlib.import_module('ubo_app.store.services.speech_recognition')

    spec = importlib.util.spec_from_file_location(
        'speech_recognition_matching',
        SERVICE_PATH / 'matching.py',
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    return SimpleNamespace(
        expand_phrases=module.expand_phrases,
        match_recognition=module.match_recognition,
        Intent=sr.SpeechRecognitionIntent,
        IntentDetection=sr.SpeechRecognitionReportIntentDetectionAction,
    )


def _intent(matching: SimpleNamespace, **kwargs: object) -> object:
    defaults = {
        'id': 'lights',
        'label': 'Lights',
        'phrases': ['turn on the lights'],
        'action_keys': ['rgb:red'],
    }
    return matching.Intent(**{**defaults, **kwargs})


class TestTimeDateWeatherShortcuts:
    """The stage-1 shortcuts answer without ever reaching the LLM.

    These assert against the *real* ``DEFAULT_COMMANDS`` entries, so a phrasing
    regression in the shipped patterns fails here rather than on a device.
    """

    @pytest.fixture
    def defaults(self, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
        """Load the real shipped ``DEFAULT_COMMANDS``, keyed by id."""
        monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
        spec = importlib.util.spec_from_file_location(
            'speech_recognition_commands_for_matching',
            SERVICE_PATH / 'commands.py',
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return SimpleNamespace(
            by_id={command.id: command for command in module.DEFAULT_COMMANDS},
        )

    @pytest.mark.parametrize(
        ('utterance', 'expected_id'),
        [
            ('what time is it', 'default:speak-time'),
            ('what time is it right now', 'default:speak-time'),
            ('whats the time', 'default:speak-time'),
            ('tell me the time', 'default:speak-time'),
            ('what day is it', 'default:speak-date'),
            ('what day is it today', 'default:speak-date'),
            ('whats the date', 'default:speak-date'),
            ('whats todays date', 'default:speak-date'),
            ('whats the weather', 'default:speak-weather'),
            ('whats the weather like today', 'default:speak-weather'),
            ('hows the weather', 'default:speak-weather'),
            ('tell me the weather', 'default:speak-weather'),
        ],
    )
    def test_utterance_matches_its_shortcut(
        self,
        matching: SimpleNamespace,
        defaults: SimpleNamespace,
        utterance: str,
        expected_id: str,
    ) -> None:
        """Each natural phrasing resolves to the intent that answers it."""
        intents = list(defaults.by_id.values())
        action = matching.match_recognition(utterance, intents)
        assert isinstance(action, matching.IntentDetection)
        assert action.intent.id == expected_id

    def test_shortcuts_are_bound_to_the_localization_actions(
        self,
        defaults: SimpleNamespace,
    ) -> None:
        """The shortcuts fire the localization service's spoken answers."""
        assert defaults.by_id['default:speak-time'].action_keys == [
            'localization:speak-time',
        ]
        assert defaults.by_id['default:speak-date'].action_keys == [
            'localization:speak-date',
        ]
        assert defaults.by_id['default:speak-weather'].action_keys == [
            'localization:speak-weather',
        ]

    def test_an_unmatched_phrasing_falls_through_to_the_assistant(
        self,
        matching: SimpleNamespace,
        defaults: SimpleNamespace,
    ) -> None:
        """A near-miss is not force-matched — it goes to the LLM instead."""
        intents = list(defaults.by_id.values())
        assert (
            matching.match_recognition(
                'could you possibly tell me what the time is',
                intents,
            )
            is None
        )


class TestMatchRecognition:
    """Routing a recognition back to a command."""

    def test_command_phrase_reports_intent_detection(
        self,
        matching: SimpleNamespace,
    ) -> None:
        """A shortcut phrase resolves to its intent."""
        intent = _intent(matching)
        action = matching.match_recognition('turn on the lights', [intent])
        assert isinstance(action, matching.IntentDetection)
        assert action.intent is intent
        assert action.text == 'turn on the lights'

    def test_patterns_are_expanded(self, matching: SimpleNamespace) -> None:
        """The grammar is the expansion, so matching has to expand too."""
        intent = _intent(matching, phrases=['(turn|switch) on the lights'])
        action = matching.match_recognition('switch on the lights', [intent])
        assert isinstance(action, matching.IntentDetection)

    def test_unmatched_text_resolves_to_nothing(
        self,
        matching: SimpleNamespace,
    ) -> None:
        """`[unk]` noise from the grammar is dropped rather than dispatched."""
        intent = _intent(matching)
        assert matching.match_recognition('what is the weather', [intent]) is None

    def test_the_old_vosk_stop_phrase_is_not_matched(
        self,
        matching: SimpleNamespace,
    ) -> None:
        """Vosk only matches shortcuts; stopping belongs to the wake engines."""
        intent = _intent(matching)
        assert matching.match_recognition('okay enough', [intent]) is None

    def test_matching_is_case_insensitive(self, matching: SimpleNamespace) -> None:
        """Vosk emits lowercase, but the deferred cloud-STT source will not."""
        intent = _intent(matching)
        action = matching.match_recognition('Turn On The Lights', [intent])
        assert isinstance(action, matching.IntentDetection)
        # The original casing is preserved for the event's phrase.
        assert action.text == 'Turn On The Lights'


class TestExpandPhrases:
    """A malformed pattern must not take the whole command set down."""

    def test_invalid_pattern_falls_back_to_a_literal(
        self,
        matching: SimpleNamespace,
    ) -> None:
        """An unbalanced pattern is used verbatim rather than raising."""
        assert matching.expand_phrases(['(unbalanced']) == ['(unbalanced']
