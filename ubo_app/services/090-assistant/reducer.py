# ruff: noqa: D100, D103
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from engines_registry import (
    IMAGE_GENERATOR_ENGINES,
    LLM_ENGINES,
    STT_ENGINES,
    TTS_ENGINES,
)
from redux import CompleteReducerResult, InitializationActionError
from redux.basic_types import InitAction

from ubo_app.colors import DANGER_COLOR
from ubo_app.logger import logger
from ubo_app.store.services.assistant import (
    DEFAULT_MODELS,
    DEFAULT_SYSTEM_PROMPT_ID,
    DEFAULT_VOICES,
    AssistantAction,
    AssistantAddElevenLabsVoiceAction,
    AssistantAddGenericLLMProviderAction,
    AssistantAddMoonshineDownloadedModelAction,
    AssistantAddSystemPromptAction,
    AssistantCancelRequestAction,
    AssistantCancelRequestEvent,
    AssistantCompleteAction,
    AssistantDeleteElevenLabsVoiceAction,
    AssistantDeleteKokoroAction,
    AssistantDeleteKokoroEvent,
    AssistantDeleteMoonshineModelAction,
    AssistantDeleteMoonshineModelEvent,
    AssistantDeleteOllamaModelAction,
    AssistantDeleteOllamaModelEvent,
    AssistantDeletePiperVoiceAction,
    AssistantDeletePiperVoiceEvent,
    AssistantDeleteVoskModelAction,
    AssistantDeleteVoskModelEvent,
    AssistantDownloadKokoroAction,
    AssistantDownloadKokoroEvent,
    AssistantDownloadMoonshineModelAction,
    AssistantDownloadMoonshineModelEvent,
    AssistantDownloadOllamaModelAction,
    AssistantDownloadOllamaModelEvent,
    AssistantDownloadPiperVoiceAction,
    AssistantDownloadPiperVoiceEvent,
    AssistantDownloadVoskModelAction,
    AssistantDownloadVoskModelEvent,
    AssistantEvent,
    AssistantGenericLLMProviderChangedEvent,
    AssistantGenericLLMProviderRemovedEvent,
    AssistantHandleReportEvent,
    AssistantLLMName,
    AssistantModelChangedEvent,
    AssistantOllamaThinkingChangedEvent,
    AssistantPipelineStage,
    AssistantRemoveGenericLLMProviderAction,
    AssistantRemoveMoonshineDownloadedModelAction,
    AssistantRemoveSystemPromptAction,
    AssistantReportAction,
    AssistantRequestMicStreamEvent,
    AssistantRunPipelineAction,
    AssistantRunPipelineEvent,
    AssistantSelectGenericLLMProviderAction,
    AssistantSetConversationEndPhrasesAction,
    AssistantSetElevenLabsAvailableVoicesAction,
    AssistantSetIsActiveAction,
    AssistantSetKokoroDownloadedAction,
    AssistantSetMistralAvailableVoicesAction,
    AssistantSetMoonshineDownloadingAction,
    AssistantSetOllamaDownloadedModelsAction,
    AssistantSetOllamaModelCapabilitiesAction,
    AssistantSetOllamaThinkingAction,
    AssistantSetPiperDownloadedVoicesAction,
    AssistantSetSelectedImageGeneratorAction,
    AssistantSetSelectedKokoroVoiceAction,
    AssistantSetSelectedLLMAction,
    AssistantSetSelectedModelAction,
    AssistantSetSelectedMoonshineModelAction,
    AssistantSetSelectedPiperVoiceAction,
    AssistantSetSelectedSTTAction,
    AssistantSetSelectedTTSAction,
    AssistantSetSelectedVoiceAction,
    AssistantSetSelectedVoskModelAction,
    AssistantSetVoskDownloadedModelsAction,
    AssistantStartListeningAction,
    AssistantState,
    AssistantStopListeningAction,
    AssistantStopTalkingAction,
    AssistantStopTalkingEvent,
    AssistantSTTName,
    AssistantSynthesizeAction,
    AssistantToggleListeningAction,
    AssistantToggleSystemPromptAction,
    AssistantTranscribeAction,
    AssistantTTSName,
    AssistantUpdateProvidersAction,
    AssistantVoiceChangedEvent,
    CustomLLMModel,
    ElevenLabsVoiceEntry,
    GenericLLMProvider,
    MoonshineDownloadedModels,
    StopTalkingPhraseStopReason,
    SystemPrompt,
    UserStopReason,
    WakePhraseMatcher,
    WakePhraseTriggerSource,
    compose_active_system_prompt,
    resolve_policy,
)
from ubo_app.store.services.audio import (
    AudioAction,
    AudioDevice,
    AudioSetMuteStatusAction,
    AudioStopPlaybackAction,
)
from ubo_app.store.services.notifications import (
    Chime,
    Importance,
    Notification,
    NotificationDisplayType,
    NotificationsAddAction,
)
from ubo_app.store.services.rgb_ring import (
    RgbRingBlankAction,
    RgbRingBlinkAction,
    RgbRingRainbowAction,
)
from ubo_app.store.services.speech_recognition import WakeMode

if TYPE_CHECKING:
    from redux import ReducerResult

    from ubo_app.store.services.notifications import NotificationsAction
    from ubo_app.store.services.rgb_ring import RgbRingAction


def _at_least_one_system_prompt_notification() -> NotificationsAddAction:
    return NotificationsAddAction(
        notification=Notification(
            id='assistant:system_prompt:invalid',
            title='System Prompt',
            content='At least one system prompt must be enabled.',
            color=DANGER_COLOR,
            display_type=NotificationDisplayType.FLASH,
        ),
    )


def _make_run_pipeline_event(  # noqa: PLR0913
    state: AssistantState,
    *,
    session_id: str,
    stages: list[AssistantPipelineStage],
    audio: bytes = b'',
    text: str = '',
    sample_rate: int = 16000,
    num_channels: int = 1,
    stt_provider: AssistantSTTName | None = None,
    llm_provider: AssistantLLMName | None = None,
    tts_provider: AssistantTTSName | None = None,
    llm_model: str | None = None,
    system_prompt: str | None = None,
    enable_tools: bool = False,
    play_locally: bool = True,
    include_test_tool: bool = False,
) -> AssistantRunPipelineEvent:
    """Build the canonical run-pipeline event, resolving providers/model from state."""
    resolved_llm = llm_provider if llm_provider is not None else state.selected_llm
    resolved_tts = tts_provider if tts_provider is not None else state.selected_tts
    return AssistantRunPipelineEvent(
        session_id=session_id,
        stages=stages,
        audio=audio,
        text=text,
        sample_rate=sample_rate,
        num_channels=num_channels,
        stt_provider=stt_provider if stt_provider is not None else state.selected_stt,
        llm_provider=resolved_llm,
        tts_provider=resolved_tts,
        llm_model=llm_model
        if llm_model is not None
        else state.selected_models.get(resolved_llm, DEFAULT_MODELS[resolved_llm]),
        system_prompt=system_prompt,
        enable_tools=enable_tools,
        play_locally=play_locally,
        include_test_tool=include_test_tool,
        # Resolve per-engine selections so the request handler doesn't fall
        # back to hardcoded module defaults (live and one-shot pipelines must
        # agree on the same Vosk model / Piper voice / Kokoro voice / cloud voice).
        vosk_model_id=state.selected_vosk_model,
        moonshine_model_id=state.selected_moonshine_model,
        piper_voice_id=state.selected_piper_voice,
        kokoro_voice_id=state.selected_kokoro_voice,
        tts_voice_id=state.selected_voices.get(
            resolved_tts,
            DEFAULT_VOICES.get(resolved_tts, ''),
        ),
    )


def reducer(
    state: AssistantState | None,
    action: AssistantAction | AudioAction,
) -> ReducerResult[
    AssistantState,
    RgbRingAction | NotificationsAction | AudioAction | AssistantAction,
    AssistantEvent,
]:
    if state is None:
        if isinstance(action, InitAction):
            return AssistantState()

        raise InitializationActionError(action)

    match action:
        case AssistantSetIsActiveAction():
            return replace(state, is_active=action.is_active)

        case AssistantSetConversationEndPhrasesAction(phrases=phrases):
            # Update the conversation entry in the policy table, and — if the
            # conversation source is currently active — the live ``active_policy``
            # the subprocess watches, so a mid-conversation edit takes effect now.
            new_policies = tuple(
                replace(
                    entry,
                    policy=replace(entry.policy, end_of_turn_phrases=phrases),
                )
                if isinstance(entry.matcher, WakePhraseMatcher)
                and entry.matcher.mode is WakeMode.CONVERSATION
                else entry
                for entry in state.policies
            )
            new_active_policy = state.active_policy
            if (
                isinstance(state.active_source, WakePhraseTriggerSource)
                and state.active_source.mode is WakeMode.CONVERSATION
                and state.active_policy is not None
            ):
                new_active_policy = replace(
                    state.active_policy,
                    end_of_turn_phrases=phrases,
                )
            return replace(
                state,
                policies=new_policies,
                active_policy=new_active_policy,
            )

        case AssistantSetSelectedSTTAction():
            return replace(state, selected_stt=action.stt_name)

        case AssistantSetSelectedLLMAction():
            return replace(state, selected_llm=action.llm_name)

        case AssistantSetSelectedTTSAction():
            return replace(state, selected_tts=action.tts_name)

        case AssistantSetSelectedImageGeneratorAction():
            return replace(state, selected_image_generator=action.image_generator_name)

        case AssistantSetSelectedModelAction():
            llm_name = action.llm_name or state.selected_llm
            new_state = replace(
                state,
                selected_models={
                    **state.selected_models,
                    llm_name: action.model,
                },
            )
            if action.custom_models is not None:
                new_state = replace(
                    new_state,
                    custom_llm_models=(
                        *(
                            entry
                            for entry in state.custom_llm_models
                            if entry.llm_name != llm_name
                        ),
                        *(
                            CustomLLMModel(llm_name=llm_name, model=model)
                            for model in dict.fromkeys(action.custom_models)
                        ),
                    ),
                )
            return CompleteReducerResult(
                state=new_state,
                events=[
                    AssistantModelChangedEvent(
                        llm_name=llm_name,
                        model=action.model,
                    ),
                ],
            )

        case AssistantSetSelectedVoiceAction():
            # Emit an event (not a plain update) because the subprocess can't
            # track the ``selected_voices`` dict via a gRPC autorun — mirrors
            # the LLM model-change path above.
            new_state = replace(
                state,
                selected_voices={
                    **state.selected_voices,
                    action.tts_name: action.voice_id,
                },
            )
            return CompleteReducerResult(
                state=new_state,
                events=[
                    AssistantVoiceChangedEvent(
                        tts_name=action.tts_name,
                        voice_id=action.voice_id,
                    ),
                ],
            )

        case AssistantDownloadOllamaModelAction():
            return CompleteReducerResult(
                state=state,
                events=[AssistantDownloadOllamaModelEvent(model=action.model)],
            )

        case AssistantSetOllamaModelCapabilitiesAction():
            return replace(
                state,
                ollama_model_capabilities={
                    **state.ollama_model_capabilities,
                    action.model: tuple(action.capabilities),
                },
            )

        case AssistantSetOllamaDownloadedModelsAction():
            return replace(
                state,
                ollama_downloaded_models=tuple(action.models),
                ollama_downloaded_models_refreshed=True,
            )

        case AssistantSetOllamaThinkingAction():
            return CompleteReducerResult(
                state=replace(
                    state,
                    ollama_thinking_enabled={
                        **state.ollama_thinking_enabled,
                        action.model: action.enabled,
                    },
                ),
                events=[
                    AssistantOllamaThinkingChangedEvent(
                        model=action.model,
                        enabled=action.enabled,
                    ),
                ],
            )

        case AssistantSetSelectedPiperVoiceAction():
            # Plain state update — the assistant subprocess tracks
            # ``selected_piper_voice`` via a gRPC autorun, and
            # ``PiperTTSService.run_tts`` reconciles the loaded model with
            # the selection before each utterance, so no event is needed.
            return replace(state, selected_piper_voice=action.voice_id)

        case AssistantDownloadPiperVoiceAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantDownloadPiperVoiceEvent(voice_id=action.voice_id),
                ],
            )

        case AssistantSetPiperDownloadedVoicesAction():
            return replace(
                state,
                piper_downloaded_voices=tuple(action.voices),
            )

        case AssistantSetSelectedKokoroVoiceAction():
            # Plain state update — the assistant subprocess tracks
            # ``selected_kokoro_voice`` via a gRPC autorun and
            # ``KokoroTTSService`` rewrites its settings before the next
            # utterance, so no event is needed.
            return replace(state, selected_kokoro_voice=action.voice_id)

        case AssistantDownloadKokoroAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantDownloadKokoroEvent(voice_id=action.voice_id),
                ],
            )

        case AssistantSetKokoroDownloadedAction():
            return replace(state, kokoro_is_downloaded=action.downloaded)

        case AssistantAddElevenLabsVoiceAction():
            # Append, or update the name when an existing id is re-added.
            entry = ElevenLabsVoiceEntry(id=action.voice_id, label=action.name)
            others = tuple(
                voice
                for voice in state.elevenlabs_voices
                if voice.id != action.voice_id
            )
            return replace(state, elevenlabs_voices=(*others, entry))

        case AssistantDeleteElevenLabsVoiceAction():
            remaining = tuple(
                voice
                for voice in state.elevenlabs_voices
                if voice.id != action.voice_id
            )
            was_selected = (
                state.selected_voices.get(AssistantTTSName.ELEVENLABS)
                == action.voice_id
            )
            selected_voices = state.selected_voices
            if was_selected:
                # Fall back to '' so the subprocess resolves the primary voice
                # from the ELEVENLABS_VOICE_ID secret — kept pure (no secret
                # read inside the reducer).
                selected_voices = {
                    **state.selected_voices,
                    AssistantTTSName.ELEVENLABS: '',
                }
            new_state = replace(
                state,
                elevenlabs_voices=remaining,
                selected_voices=selected_voices,
            )
            if was_selected:
                # Notify the subprocess so a live ElevenLabs service stops using
                # the just-deleted voice (mirrors the select path) — without it
                # the deleted voice lingers until restart or another selection.
                return CompleteReducerResult(
                    state=new_state,
                    events=[
                        AssistantVoiceChangedEvent(
                            tts_name=AssistantTTSName.ELEVENLABS,
                            voice_id='',
                        ),
                    ],
                )
            return new_state

        case AssistantSetElevenLabsAvailableVoicesAction():
            return replace(
                state,
                elevenlabs_available_voices=tuple(action.voices),
            )

        case AssistantSetMistralAvailableVoicesAction():
            return replace(
                state,
                mistral_available_voices=tuple(action.voices),
            )

        case AssistantSetSelectedVoskModelAction():
            # Plain state update — the assistant subprocess tracks
            # ``selected_vosk_model`` via a gRPC autorun and the
            # speech-recognition VoskEngine reloads the model on the next
            # recognizer reset, so no event is needed here.
            return replace(state, selected_vosk_model=action.model_id)

        case AssistantDownloadVoskModelAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantDownloadVoskModelEvent(model_id=action.model_id),
                ],
            )

        case AssistantSetVoskDownloadedModelsAction():
            return replace(
                state,
                vosk_downloaded_models=tuple(action.models),
            )

        case AssistantSetSelectedMoonshineModelAction():
            # Selection only — the subprocess loads the model from cache if it's
            # already downloaded. Downloads are a separate explicit action so a
            # boot-time selection never triggers a surprise download.
            return replace(state, selected_moonshine_model=action.model_id)

        case AssistantDownloadMoonshineModelAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantDownloadMoonshineModelEvent(model_id=action.model_id),
                ],
            )

        case AssistantDeleteMoonshineModelAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantDeleteMoonshineModelEvent(model_id=action.model_id),
                ],
            )

        case AssistantAddMoonshineDownloadedModelAction():
            if action.model_id in state.moonshine_downloaded_models:
                return state
            updated_models = (
                *state.moonshine_downloaded_models,
                action.model_id,
            )
            return replace(
                state,
                moonshine_downloaded_models=updated_models,
                moonshine_downloaded_models_wrapper=MoonshineDownloadedModels(
                    items=list(updated_models),
                ),
            )

        case AssistantRemoveMoonshineDownloadedModelAction():
            updated_models = tuple(
                model_id
                for model_id in state.moonshine_downloaded_models
                if model_id != action.model_id
            )
            return replace(
                state,
                moonshine_downloaded_models=updated_models,
                moonshine_downloaded_models_wrapper=MoonshineDownloadedModels(
                    items=list(updated_models),
                ),
            )

        case AssistantSetMoonshineDownloadingAction():
            return replace(
                state,
                moonshine_downloading_model=action.model_id,
            )

        case AssistantDeleteOllamaModelAction():
            return CompleteReducerResult(
                state=state,
                events=[AssistantDeleteOllamaModelEvent(model=action.model)],
            )

        case AssistantDeletePiperVoiceAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantDeletePiperVoiceEvent(voice_id=action.voice_id),
                ],
            )

        case AssistantDeleteKokoroAction():
            return CompleteReducerResult(
                state=state,
                events=[AssistantDeleteKokoroEvent()],
            )

        case AssistantDeleteVoskModelAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantDeleteVoskModelEvent(model_id=action.model_id),
                ],
            )

        case AssistantUpdateProvidersAction():
            all_engines = {
                **STT_ENGINES,
                **TTS_ENGINES,
                **LLM_ENGINES,
                **IMAGE_GENERATOR_ENGINES,
            }
            # Build setup status dict - this is the source of truth
            # Use getattr since not all engines have is_setup (only NeedsSetupMixin)
            provider_setup_status = {
                engine.name: getattr(engine, 'is_setup', True)
                for engine in all_engines.values()
            }
            return replace(
                state,
                provider_setup_status=provider_setup_status,
            )

        case AssistantAddSystemPromptAction():
            # Upsert by id so the edit flow (which reuses the entry's existing
            # id even when the label changes) updates in place and keeps its
            # list/composition position. The enabled flag is carried over so
            # editing never silently deactivates a prompt that was in use.
            prompt_id = action.prompt_id.strip()
            label = action.label.strip()
            content = action.content.strip()
            if (
                not prompt_id
                or prompt_id == DEFAULT_SYSTEM_PROMPT_ID
                or not label
                or not content
            ):
                return state
            existing_index = next(
                (
                    index
                    for index, prompt in enumerate(state.system_prompts)
                    if prompt.id == prompt_id
                ),
                None,
            )
            if existing_index is not None:
                previous = state.system_prompts[existing_index]
                updated = SystemPrompt(
                    id=prompt_id,
                    label=label,
                    content=content,
                    is_enabled=previous.is_enabled,
                )
                system_prompts = (
                    *state.system_prompts[:existing_index],
                    updated,
                    *state.system_prompts[existing_index + 1 :],
                )
            else:
                system_prompts = (
                    *state.system_prompts,
                    SystemPrompt(
                        id=prompt_id,
                        label=label,
                        content=content,
                        is_enabled=True,
                    ),
                )
            return replace(
                state,
                system_prompts=system_prompts,
                active_system_prompt=compose_active_system_prompt(system_prompts),
            )

        case AssistantRemoveSystemPromptAction():
            system_prompts = tuple(
                prompt
                for prompt in state.system_prompts
                if prompt.id != action.prompt_id
            )
            active_system_prompt = compose_active_system_prompt(system_prompts)
            # Never leave zero system prompts enabled: if the last enabled
            # custom prompt is removed while Default is off, re-enable Default.
            is_default_enabled = (
                state.is_default_system_prompt_enabled or not active_system_prompt
            )
            return replace(
                state,
                system_prompts=system_prompts,
                is_default_system_prompt_enabled=is_default_enabled,
                active_system_prompt=active_system_prompt,
            )

        case AssistantToggleSystemPromptAction():
            if action.prompt_id == DEFAULT_SYSTEM_PROMPT_ID:
                if (
                    state.is_default_system_prompt_enabled
                    and not state.active_system_prompt
                ):
                    return CompleteReducerResult(
                        state=state,
                        actions=[_at_least_one_system_prompt_notification()],
                    )
                return replace(
                    state,
                    is_default_system_prompt_enabled=(
                        not state.is_default_system_prompt_enabled
                    ),
                )
            target = next(
                (
                    prompt
                    for prompt in state.system_prompts
                    if prompt.id == action.prompt_id
                ),
                None,
            )
            if target is None:
                return state
            if (
                target.is_enabled
                and not state.is_default_system_prompt_enabled
                and not any(
                    prompt.is_enabled and prompt.content.strip()
                    for prompt in state.system_prompts
                    if prompt.id != action.prompt_id
                )
            ):
                return CompleteReducerResult(
                    state=state,
                    actions=[_at_least_one_system_prompt_notification()],
                )
            system_prompts = tuple(
                replace(prompt, is_enabled=not prompt.is_enabled)
                if prompt.id == action.prompt_id
                else prompt
                for prompt in state.system_prompts
            )
            return replace(
                state,
                system_prompts=system_prompts,
                active_system_prompt=compose_active_system_prompt(system_prompts),
            )

        case AssistantAddGenericLLMProviderAction():
            # Upsert by id so re-running a registration (e.g. re-preparing the
            # Hermes composition) replaces the entry instead of duplicating it.
            providers = (
                *(
                    provider
                    for provider in state.generic_llm_providers
                    if provider.provider_id != action.provider_id
                ),
                GenericLLMProvider(
                    provider_id=action.provider_id,
                    label=action.label,
                ),
            )
            return replace(state, generic_llm_providers=providers)

        case AssistantRemoveGenericLLMProviderAction():
            was_selected = state.selected_generic_llm_provider == action.provider_id
            new_state = replace(
                state,
                generic_llm_providers=tuple(
                    provider
                    for provider in state.generic_llm_providers
                    if provider.provider_id != action.provider_id
                ),
            )
            if was_selected:
                new_state = replace(new_state, selected_generic_llm_provider='')
                if state.selected_llm == AssistantLLMName.GENERIC:
                    new_state = replace(
                        new_state,
                        selected_llm=AssistantLLMName.OLLAMA,
                    )
            return CompleteReducerResult(
                state=new_state,
                events=[
                    AssistantGenericLLMProviderRemovedEvent(
                        provider_id=action.provider_id,
                        was_selected=was_selected,
                    ),
                ],
            )

        case AssistantSelectGenericLLMProviderAction():
            # The event is emitted even when the same provider is re-selected:
            # the subprocess must re-read the canonical secrets after
            # credential edits, and its ``selected_llm`` autorun won't refire
            # while the value stays ``generic_llm``.
            return CompleteReducerResult(
                state=replace(
                    state,
                    selected_generic_llm_provider=action.provider_id,
                ),
                events=[
                    AssistantGenericLLMProviderChangedEvent(
                        provider_id=action.provider_id,
                    ),
                ],
            )

        case AssistantReportAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    AssistantHandleReportEvent(
                        source_id=action.source_id,
                        data=action.data,
                    ),
                ],
            )

        case AudioSetMuteStatusAction(device=AudioDevice.INPUT):
            return replace(state, is_microphone_mute=action.is_mute)

        case AssistantStartListeningAction():
            if state.is_microphone_mute:
                return CompleteReducerResult(
                    state=state,
                    actions=[
                        NotificationsAddAction(
                            notification=Notification(
                                title='Microphone Muted',
                                content='Microphone is mute. Unmute to speak.',
                                importance=Importance.HIGH,
                                icon='󰍭',
                                display_type=NotificationDisplayType.STICKY,
                                chime=Chime.FAILURE,
                            ),
                        ),
                    ],
                )
            if action.source is None:
                logger.warning(
                    'AssistantStartListeningAction dispatched without a source; '
                    'no per-trigger policy will apply',
                )
            return CompleteReducerResult(
                state=state(
                    is_listening=True,
                    active_source=action.source,
                    active_policy=resolve_policy(state.policies, action.source),
                    active_audio_source=action.audio_source,
                ),
                actions=[RgbRingRainbowAction(rounds=0, wait=800)],
                # Tell the satellite to start streaming. Harmless when the
                # device initiated the session itself — it is already
                # capturing, and the event is idempotent.
                events=[
                    AssistantRequestMicStreamEvent(
                        audio_source=action.audio_source,
                        is_active=True,
                    ),
                ]
                if action.audio_source
                else [],
            )

        case AssistantStopListeningAction():
            if action.reason is None:
                logger.warning(
                    'AssistantStopListeningAction dispatched without a reason',
                )
            return CompleteReducerResult(
                state=state(
                    is_listening=False,
                    active_source=None,
                    active_policy=None,
                    active_audio_source='',
                    last_stop_reason=action.reason,
                ),
                actions=[RgbRingBlankAction()],
                # Addressed with the source being torn down, read before the
                # state clears it.
                events=[
                    AssistantRequestMicStreamEvent(
                        audio_source=state.active_audio_source,
                        is_active=False,
                    ),
                ]
                if state.active_audio_source
                else [],
            )

        case AssistantStopTalkingAction(phrase=phrase, detector=detector):
            return CompleteReducerResult(
                state=state,
                actions=[
                    RgbRingBlinkAction(
                        color=(255, 0, 255),
                        repetitions=1,
                        wait=200,
                    ),
                    # Pipecat's InterruptionFrame stops the TTS service, but the
                    # core's audio_manager has a multi-second queue of already-
                    # dispatched AudioSample chunks. AudioStopPlaybackAction
                    # clears that queue and stops the current PCM stream so the
                    # speaker falls silent immediately.
                    AudioStopPlaybackAction(),
                    # The user wants to fully exit the interaction — silence
                    # the bot AND end any active listening session, so any
                    # subsequent words don't get captured as a follow-up turn.
                    # Forward the exact stop phrase + detecting engine.
                    AssistantStopListeningAction(
                        reason=StopTalkingPhraseStopReason(
                            phrase=phrase,
                            detector=detector,
                        ),
                    ),
                ],
                events=[AssistantStopTalkingEvent()],
            )

        case AssistantToggleListeningAction():
            if state.is_listening:
                # Currently listening, stop it.
                stop_reason = (
                    UserStopReason(source=action.source)
                    if action.source is not None
                    else None
                )
                return CompleteReducerResult(
                    state=state(
                        is_listening=False,
                        active_source=None,
                        active_policy=None,
                        active_audio_source='',
                        last_stop_reason=stop_reason,
                    ),
                    actions=[RgbRingBlankAction()],
                    events=[
                        AssistantRequestMicStreamEvent(
                            audio_source=state.active_audio_source,
                            is_active=False,
                        ),
                    ]
                    if state.active_audio_source
                    else [],
                )
            # Not listening, start it (with mute check)
            if state.is_microphone_mute:
                return CompleteReducerResult(
                    state=state,
                    actions=[
                        NotificationsAddAction(
                            notification=Notification(
                                title='Microphone Muted',
                                content='Microphone is mute. Unmute to speak.',
                                importance=Importance.HIGH,
                                icon='󰍭',
                                display_type=NotificationDisplayType.STICKY,
                                chime=Chime.FAILURE,
                            ),
                        ),
                    ],
                )
            return CompleteReducerResult(
                state=state(
                    is_listening=True,
                    active_source=action.source,
                    active_policy=resolve_policy(state.policies, action.source),
                    active_audio_source=action.audio_source,
                ),
                actions=[RgbRingRainbowAction(rounds=0, wait=800)],
                # Tell the satellite to start streaming. Harmless when the
                # device initiated the session itself — it is already
                # capturing, and the event is idempotent.
                events=[
                    AssistantRequestMicStreamEvent(
                        audio_source=action.audio_source,
                        is_active=True,
                    ),
                ]
                if action.audio_source
                else [],
            )

        case AssistantTranscribeAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    _make_run_pipeline_event(
                        state,
                        session_id=action.session_id,
                        stages=[AssistantPipelineStage.STT],
                        audio=action.audio,
                        sample_rate=action.sample_rate,
                        num_channels=action.num_channels,
                        stt_provider=action.stt_provider,
                    ),
                ],
            )

        case AssistantSynthesizeAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    _make_run_pipeline_event(
                        state,
                        session_id=action.session_id,
                        stages=[AssistantPipelineStage.TTS],
                        text=action.text,
                        tts_provider=action.tts_provider,
                        play_locally=action.play_locally,
                    ),
                ],
            )

        case AssistantCompleteAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    _make_run_pipeline_event(
                        state,
                        session_id=action.session_id,
                        stages=[AssistantPipelineStage.LLM],
                        text=action.text,
                        llm_provider=action.llm_provider,
                        system_prompt=action.system_prompt,
                        enable_tools=action.enable_tools,
                    ),
                ],
            )

        case AssistantRunPipelineAction():
            return CompleteReducerResult(
                state=state,
                events=[
                    _make_run_pipeline_event(
                        state,
                        session_id=action.session_id,
                        stages=action.stages,
                        audio=action.audio,
                        text=action.text,
                        sample_rate=action.sample_rate,
                        num_channels=action.num_channels,
                        stt_provider=action.stt_provider,
                        llm_provider=action.llm_provider,
                        tts_provider=action.tts_provider,
                        llm_model=action.llm_model,
                        system_prompt=action.system_prompt,
                        enable_tools=action.enable_tools,
                        play_locally=action.play_locally,
                        include_test_tool=action.include_test_tool,
                    ),
                ],
            )

        case AssistantCancelRequestAction():
            return CompleteReducerResult(
                state=state,
                events=[AssistantCancelRequestEvent(session_id=action.session_id)],
            )

        case _:
            return state
