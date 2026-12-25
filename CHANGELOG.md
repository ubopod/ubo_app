# Changelog

Starting with [2.0.0](docs/releases/2.0.0.md), user-facing release notes live
under `docs/releases/`. This changelog keeps the historical pre-2.0 release
history and may still collect terse maintainer-oriented entries during a release
cycle.

## Upcoming
- fix(gui): closing a page or notification that covered a menu returns to the
  menu page it was opened from. The screen went back to the first page while the
  buttons still acted on the other one, so pressing Stop on a Docker app could
  open its logs
- feat(docker): multi-container apps such as Home Assistant get an Update menu
  item. It pulls the newest images and, if the app is running, restarts it on
  them, then removes the images they replaced. It says whether the app was
  updated or was already up to date
- fix(docker): deleting Immich or n8n no longer deletes its data. Photos,
  databases, workflows and credentials stay on the device and are used again
  after a reinstall. This also covers apps installed before this release. The
  Delete Application dialog no longer claims data is deleted for the bundled apps
  that keep it on the device
- feat(rgb-ring): Settings → Hardware → LED Ring sets the ring's brightness:
  Default (full brightness, as before), Auto or Manual. Auto follows the on-board
  light sensor on a log scale, down to the dimmest step the ring can show
  (1/255) in a dark room so a sleeper isn't disturbed, and caps the ring at 30%
  from midnight to 07:00. The ring sits next to the sensor, so Auto only trusts
  a reading taken after the ring has been dark for 2 s, and keeps the last one
  while the ring is lit; otherwise a lit ring would raise the reading and
  brighten itself in a loop. The LED daemon streams the ring's lit/dark changes
  to the core over a new `led watch` command, so this is event-driven, with no
  polling. With no working sensor the time alone decides. Adjust brightness
  opens a page where Up/Down step the level by 10% with a live preview on the
  ring, and switches to Manual. Levels are perceived brightness: a gamma 2.2
  curve maps them to the LEDs' linear duty cycle, so 10% is dim instead of
  looking like a third. The mode and level persist. The LED daemon rounds
  instead of truncating, keeps a lit channel at 1 or above so dim colors don't
  vanish, and applies a lone brightness change without stopping the running
  animation. The new `RgbRingChangeManualBrightnessAction`,
  `RgbRingSetAmbientLuxAction`, `RgbRingSetBrightnessModeAction` and
  `RgbRingSetIsLitAction` renumber the Action oneof after them, so clients must
  be rebuilt with this release
- fix(gui): the generic `status` page no longer draws a multi-line text over
  its icon. The icon and text are centered as a group, and a text too long for
  the screen steps its font down until it fits
- feat(audio): Settings → Hardware → Audio → Notification sounds sets which
  chimes play: All (the default), Important only (high and critical
  notifications) or Silent. The startup, volume, power-off/reboot and wake-word
  chimes always play; the ring still blinks and the screen reader still reads.
  At any level but All, a bell icon in the top status bar shows it: bell-sleep
  for Important only, bell-off for Silent. The Home Assistant `chime` command is
  muted at Silent. `StatusBarData` gains `header_icons`, drawn in the top bar by
  every client; the new `AudioSetNotificationSoundLevelAction` renumbers the
  Action oneof after it, so clients must be rebuilt with this release
- feat(speech-recognition): the on-device voice commands move from Settings →
  Accessibility → Voice Shortcuts to Settings → Assistant → Local Commands, just
  below Wake Up, so every voice feature is under Assistant. Saved commands and
  their bindings are unchanged
- fix(assistant): the OpenAI LLM provider uses the Responses API instead of Chat
  Completions, in conversations and one-shot requests. Newer models such as
  `gpt-6-luna` reject function tools with reasoning on Chat Completions, so every
  conversation with them failed. Reasoning models pipecat lists get their lowest
  reasoning effort; other models run at OpenAI's default
- chore(assistant): upgrade pipecat-ai from 1.4.0 to 1.17.0 (with mcp 2, aiohttp
  3.14 and anthropic 1.x; openai stays below 3). Fixes memory growth in the
  service switchers over long sessions and halves import time. Behaviour changes:
  Google Vertex now uses `gemini-3.8-flash` in the `global` location, OpenAI STT
  uses `gpt-transcribe` and AssemblyAI uses `assemblyai-stt-3-7-realtime-agent`
  (pipecat's new defaults). Claude models other than Sonnet 5.5 still run at
  Anthropic's default effort, and ElevenLabs TTS still holds frames until each
  turn's audio has played
- feat(assistant): add a custom model name to a cloud LLM provider's model list
  (OpenAI, Grok, Cerebras, Anthropic, Qwen, DeepSeek, OpenRouter, Mistral, Venice)
  from Manage → provider → Model → Add Custom Model. The name is typed in the web
  UI and tested with one short completion before it is saved; if the test fails,
  the provider's error is shown with Try Again, Use Anyway and Cancel. The test
  sends one harmless tool, as live conversations always send tools, so a model
  that rejects them fails the test instead of the first conversation
- feat(assistant): `AssistantSetSelectedModelAction` gains an optional
  `custom_models` field that replaces the provider's custom list, and
  `AssistantState` gains `custom_llm_models`. `AssistantRunPipelineAction` and
  `AssistantRunPipelineEvent` gain `include_test_tool`, which gives a one-shot
  LLM request the test tool. All are appended, so no existing gRPC field or oneof
  tag changes
- feat(speech-recognition)!: remove Vosk as a wake-word and stop-phrase engine — it
  was inaccurate and decoded the microphone continuously. Vosk still handles voice
  shortcuts and speech-to-text, and now only decodes while a shortcut can be
  matched. Saved Vosk triggers are dropped on upgrade, with a one-time
  notification; OpenWakeWord, microWakeWord and Infrared triggers are kept
- feat(speech-recognition): new installs start with microWakeWord's "Hey Jarvis"
  (Short Chat) and "Okay Nabu" (Home Assistant), using models bundled in
  `pymicro-wakeword` (Apache-2.0). Conversation and Silence have no
  default wake word. Home Assistant mode starts off, so "Okay Nabu" isn't listened
  for until the mode is enabled. Turning the Wyoming satellite on or off
  does the same to the mode, which also has its own switch under Wake Up → Phrases. Upgrades don't switch on new wake words
- feat(speech-recognition)!: remove the Shortcut wake mode and its 10-second command
  window, because Short Chat already checks for voice shortcuts before using the
  LLM. On upgrade, Shortcut wake words are dropped, and Infrared keys and voice
  commands are unlinked from it (commands that did nothing else are removed), with
  a one-time notification. The ESP32 "Intents" wake option is gone too
- feat(speech-recognition)!: remove the built-in "Turn on Assistant" and "Turn off
  Assistant" voice commands, including from saved commands unless their actions
  were changed. Turning the assistant off also turned off Short Chat, so it
  couldn't be turned back on by voice. Both actions can still be used for Infrared
  keys and custom commands
- feat(speech-recognition)!: `SpeechRecognitionStatus.INTENTS_WAITING` is gone from
  the gRPC API, which renumbers `ASSISTANT_WAITING` (3 → 2). `WakeMode.INTENTS` and
  `SpeechRecognitionReportIntentTimeoutAction` do nothing now, but stay so existing
  clients' numbers don't change
- feat(speech-recognition)!: `WakeWordEngineName.VOSK` is gone from the gRPC API,
  which renumbers `OPENWAKEWORD` (2 → 1) and `MICROWAKEWORD` (3 → 2); external
  clients that use this enum must update their bindings together with the core
- feat(speech-recognition)!: remove the environment variables for the old Vosk
  phrases: `UBO_INTENTS_WAKE_WORD`, `UBO_ASSISTANT_QUICK_CHAT_WAKE_PHRASE`,
  `UBO_ASSISTANT_CONVERSATION_WAKE_WORD`, `UBO_ASSISTANT_STOP_TALKING_PHRASE` and
  `UBO_HOME_ASSISTANT_WAKE_PHRASE`
- fix(speech-recognition): editing a microWakeWord trigger opens its own form
  instead of OpenWakeWord's
- fix(speech-recognition): validate a downloaded microWakeWord model in a staging
  directory under its final filenames — validating the `.part` files made
  `from_config` look for a `.tflite` that wasn't there yet, failing every model
  download
- feat(speech-recognition): upload a custom microWakeWord model as a `.tflite` +
  `.json` pair, with the manifest's `model` key normalized to the installed stem
- feat(speech-recognition): point at the wake-word training sites from the
  OpenWakeWord and microWakeWord model forms
- feat(wyoming): add secured Home Assistant Wyoming satellite and assistant-engine
  integration
- feat(wyoming,speech-recognition): detect the Home Assistant wake word on-device
  via the new `Home Assistant` wake mode (Wake Up → Phrases) and ask Home
  Assistant for an ASR-stage pipeline run, so it needs no wake-word engine of its
  own — the openWakeWord add-on is unavailable on container installs — and the
  microphone is only streamed for the duration of a command instead of
  continuously; the LED ring is green for the duration of that command
- feat(wyoming): access policies combine — a Docker bridge and explicit IP/CIDR
  sources can be permitted at once, each added and withdrawn on its own from
  `Add Policy`. No policies means loopback-only, replacing the former
  `local-only` choice; existing configuration migrates automatically
- refactor(wyoming): the satellite, engines, and discovery rows are checkboxes —
  marked is enabled — matching the WiFi hotspot toggle, and their labels drop the
  redundant `: On`/`: Off` suffix so they fit the LCD (`ASR/TTS/LLM Engines` is
  now `STT/TTS/LLM`)
- fix(wyoming): serialize listener reconciliation — starting a listener dispatches
  a status action that re-triggers the reconcile autorun, so two passes overlapped
  on the same fixed ports and the loser died with `EADDRINUSE`, dropping both
  listeners while the winner's socket stayed bound. Toggling the engines on took
  the satellite down ("Satellite: stopped") while Home Assistant stayed connected
  to a listener that no longer forwarded anything
- fix(audio,wyoming): the microphone status icon is owned solely by the audio
  service — Wyoming registered a second one with the same glyph, and since only
  the four highest-priority icons are rendered, the real (lowest-priority)
  microphone indicator was dropped off the status bar. It now keeps one position,
  always tracks the mute state, and turns green while a remote client is
  receiving the microphone
- feat(speech-recognition): match configured voice shortcuts during a QUICK_CHAT
  assistant session — a matched command runs its bound action and ends the session
  instead of being answered by the LLM (stage 1, local Vosk, offline)
- feat(assistant): expose the voice-shortcut catalog to the LLM as a
  `run_device_command` tool, so a near-miss phrasing can still trigger a shortcut
  (stage 2); omitted when no shortcuts are configured
- feat(speech-recognition): the stop-talking phrase now also dismisses the voice
  shortcut window, instead of having to wait out its 10 s timeout
- fix(assistant): a stop-talking signal now actually discards the pending user
  turn — pipecat's `InterruptionFrame` leaves the user aggregation intact and
  session teardown flushed it to the LLM, so the assistant would answer an
  utterance it had just been told to stay quiet about
- fix(speech-recognition): keep the stop-talking phrase detectable while a
  recognition is armed (it was dropped from the Vosk grammar for the whole window)

## Version 2.0.0
- fix(speech-recognition): start Vosk wake-word engine at boot without its model
- fix(speech-recognition): load Vosk model lazily so first-time setup works without restart
- test(assistant): update stale Whisker tests for the WhiskerFile/WhiskerServer split
- fix(assistant): load Piper TTS voice lazily so first-time setup works without restart
- test(view-computation): add regression tests for top-level menu fallback
- ci: force-materialize Git LFS on self-hosted pods before tests
- ci: fetch Git LFS in the test job so the boot chime can read ready.wav
- test(audio): mock simpleaudio in Docker so the boot-ready chime can't error
- feat(audio): play a ready chime when the audio service is ready at boot
- feat(speech-recognition): time out intent listening after 10s
- feat(speech-recognition): compact pattern syntax for utterances
- feat(speech-recognition): user-defined voice commands
- docs(assistant): document exposed gRPC API
- chore(dev): add cross-platform dev environment setup script
- fix(deploy): ignore orphaned ~-prefixed service dirs
- feat(infrared): map registered IR keys to core actions
- fix(audio): increase input capture period size from 20ms to 50ms
- test(assistant): cover Vosk lazy model loading and self-heal
- fix(assistant): lazy-load Vosk model so a missing model can't kill the STT slot
- fix(vscode): stop status-flow crashes from spamming on-screen errors
- fix(deploy): restart the app after all wheels are installed
- fix(render): replace props on render-view kind transition
- feat(assistant): default OpenAI image generation to gpt-image-1
- fix(assistant): don't truncate provider error messages at inner quotes
- fix(test): update menu item label for dismiss action in notifications
- fix(menu): update menu item labels for clarity and consistency
- fix(camera): update camera icon representation and add application state flag
- fix(assistant): surface live-pipeline provider errors as notifications
- fix(assistant): accept DashScope sk-ws- keys in Qwen API key pattern
- fix(assistant): linger viewfinder before capture and dedup mirrored image
- fix(keypad): keep up/down for pan/zoom on render/application views
- fix(assistant): wire Whisker file recording so the sink is started
- fix(assistant): clean up camera capture flow and stop double description
- fix(assistant): collapse camera vision to a single image_viewer
- fix(tests): fix docker LAN toggle test and update snapshot
- feat(openclaw): enhance provider selection prompts and LAN exposure configuration
- feat(docker): sort app items so that remove/delete is always last
- feat(docker): implement LAN exposure toggle for Docker apps
- fix(docker): decouple Hermes state from the image via host bind mounts
- feat(assistant): support multiple named generic LLM providers; auto-register Hermes
- fix(web-ui): submit text inputs via Flask instead of gRPC
- chore(env): set max python version for assistant and ubo gui client
- fix(ollama): enhance Ollama engine with container status handling and model download fallback
- feat(notifications): add notification action handler re-binding to support dynamic actions
- fix(constants): update default Ollama model to liquidai/lfm2.5-350m
- fix(tests): add wait_for_render method to WindowSnapshot for stable GUI state synchronization
- chore(tests): update hash values for multiple window conversation and scroll snapshots (dual snapshot for pi 4 & 5)
- fix(tests): enhance hash file handling to support multiple accepted hashes for window snapshots
- fix(chat): improve bubble height calculation to eliminate text rendering discrepancies
- fix(scripts): enhance copy behavior to ensure GUI client reflects source changes
- fix(tests): update hash values for chat widget conversation snapshots
- fix(tests): update hash values for chat widget flow window desktop snapshots
- fix(tests): improve chat widget bubble positioning to eliminate sub-pixel rendering issues
- fix(store): read hostname title at call time so the test mock applies
- fix(gui): pixel-align chat layout so text stops flaking window snapshots
- fix(gui): always paint hostname title on home updates to kill snapshot race
- fix(script): ensure virtualenv is only created if missing to prevent errors during device testing
- fix(tests): shorten assistant text in multiple snapshot files for clarity and address flaky window snapshot issue
- test(audio): log the process holding the capture device on "busy"
- fix(assistant): set conversation end-of-turn phrases to talking variants
- feat(chat): gate typed-chat entry points behind feature flags
- fix(assistant): type one-shot LLM factories as LLMService[Any]
- fix(docker): match container events by registry-stripped image path
- fix(chat): keep chat overlay open through non-streaming STT processing gap
- chore(snapshots): Add chat widget flow store and window snapshot for pi runners
- fix(keypad): add is_on_chat state to KeypadState snapshot for improved UI context handling
- feat(chat): add message_id to user messages and update echo handler to use it. This makes tests more stable
- test(snapshots): update conversation hashes and adjust end-of-turn phrases in store snapshots
- fix(chat): import kivy graphics from submodules to satisfy pyright
- refactor(chat,assistant,audio): address review findings on chat-widget branch
- feat(chat): wire pipecat assistant into chat widget
- style(assistant): lint-clean the TTS->STT round-trip script
- test(assistant): make the e2e test skip (not fail) on absent providers
- test(assistant): add LLM multi-stage chain scenarios + harden the runner
- feat(assistant): role-tag and complete the live pipeline's text feed
- test(assistant): add per-provider LLM scenarios to the round-trip script
- fix(assistant): use TTSSpeakFrame for standalone TTS requests
- test(assistant): add disposable TTS->STT round-trip script
- feat(assistant): handle parametrized pipeline requests in the ubo-service
- feat(assistant): add parametrized run-pipeline action/event to the store
- feat(chat): add send/echo test path, fix GUI scrolling, merge flow tests
- feat(chat): add chat widget for GUI client and Web UI
- fix(audio): release the exclusive ALSA capture device on close
- test(flaky): de-flake Pi-4-only service-register and subscribe-event tests
- tests(snapshots): updating desktop and pi store and window snapshots for added tests
- fix(scripts): wipe test-runner before copy so it mirrors the workspace
- fix(web-ui): harden browser mic against resource exhaustion and insecure context
- chore(rpc): stop logging high-frequency AudioReportSampleAction dispatches
- feat(assistant): route a listening session to a single audio source
- feat(web-ui): toggle mic button and stop audio dispatch from starving control actions
- fix(web-ui): resolve eslint errors fundamentally
- fix(assistant): rebuild active Ollama service when model download completes
- fix(notifications): dismiss the visible notification, not the raw stack top
- fix(assistant): match end phrases with trailing words and drop them from LLM context
- fix(assistant): flush trailing silence on push-to-talk release so streaming STT finalizes
- feat(assistant): upgrade pipecat to 1.3.0 and drop idle zero-frame keepalive
- fix(imports): never service-prefix ubo_app.* in the import override
- fix(rpc): bind betterproto casing helpers via direct import
- refactor(reducers): make all reducers pure functions
- fix(keypad): make reducers pure to fix flaky off-main-thread store error
- fix(gui): restore visible window on desktop (headless-kivy window_mode)
- chore(dependencies): update headless-kivy to version 0.13.0 across project files
- fix(tests): restore missing wifi_setup.sh referenced by test_wifi fixture
- fix(tests): update destination selector ID for consistency in file system tests
- perf(tests): early-exit stability fixture to cut snapshot-test wait time
- fix(tests): increase timeout for test_all_services_register to improve stability
- fix(tests): reload modules in test setup to avoid stale references
- fix(core): attribute loop-exception-handler errors to the owning loop
- fix(core): serialize each autorun's reactions to prevent action-registry race
- fix(tests): unblock on-device test suite
- chore(snapshot): update desktop snapshot to capture venice as provider plus .gitignore uodate
- feat(assistant): add Venice AI provider (LLM/STT/TTS) and live-refresh cloud STT/TTS keys
- test(snapshots): fixing some test issues and updating snapshots
- fix(vscode): unblock status check and return to menu after login
- feat(camera): allow clients to select camera source and feed video stream
- chore: untrack sibling client repos
- feat(assistant): user-selectable Vosk STT model per system language
- feat(assistant): add Kokoro offline TTS engine
- feat(speech-recognition): dump 5s mic buffer on wake/stop-talking phrase
- feat(assistant): stop-talking phrase also ends the listening session
- feat(assistant): conversation mode, barge-in, stop-talking phrase
- test(snapshots): updating rpi store and window snapshots
- test(store): type reducer helpers with the real state classes
- test(docker): make envoy backend-address assertion IS_RPI-aware
- test: regenerate snapshots after notifications + assistant changes
- test(store): pin class identity across spec_from_file_location reloads
- fix(camera): decouple viewfinder close from input-queue drain
- fix(notifications): auto-clear notification state on generic stack pop
- chore(rpc): register new class entries in the gRPC registry
- fix(docker): isolate event monitor bootstrap and skip exec_* noise
- test(conftest): redirect persistent store to tmp_path
- feat(download): opt-in 5% progress_step gate on download_file
- test: notification lifecycle E2E suite + flood regression
- fix(rpc): latest-wins coalescing in subscribe_store
- fix(gui-client): latest-wins transition queue
- fix(views): filter BG notifications and recompute view from inputs
- fix(notifications): move stack push/pop into the ordered reducer
- feat(piper): multi-voice catalog and per-voice download lifecycle
- feat(localization): new localization service for system language
- fix(assistant): move Ollama setup checks off dispatch path; fix cold-start gear icon
- style(infrared): unquote Callable annotation in assistant dispatch table
- refactor(tui): clean up lint and typecheck across client and tests
- feat(assistant): Ollama on-device catalog, RAM gating, and thinking toggle
- feat(assistant): gate credential UI on secrets file as source of truth
- fix(assistant): use event subscription for model changes instead of dict autorun
- feat(assistant): confirm before deleting provider credentials
- refactor(assistant): move model selection to provider detail submenu
- feat(assistant): per-provider model picker driven by selected_models
- feat(assistant): add Anthropic, Qwen, DeepSeek, OpenRouter, Mistral LLM providers
- fix(file-system): downscale large images for preview instead of refusing
- feat(tui): close WebUI parity gap with input forms, file flows, and progress visibility
- feat(assistant): per-trigger source metadata and policy-driven stop
- feat(assistant): integrate optional Pipecat Whisker debugging via environment configuration
- refactor(assistant): remove unused user turn stop strategies and simplify LLMContextAggregatorPair configuration
- refactor(assistant): introduce GenericLLMProxy for dynamic LLM/TTS/STT switching and fix UboSwitchService initialization parameters
- log(assistant): log assistant loguru output to file
- feat(docker): implement categorized app nesting and navigation support for Docker apps
- feat(web-ui): route grpc-web through envoy frontend
- feat(docker): add pangolin site runner for remote access
- Fix MCP client lifecycle for Pipecat 1.0
- Log assistant STT transcripts
- Fix assistant listening key repeat
- feat(assistant): integrate generic LLM support and update service dependencies to Pipecat 1.0 API
- Add Hermes Docker composition
- feat(docker): add OpenClaw app, per-app module structure, and startup port monitoring
- chore(tests): increase wifi test timeout and add notification test snapshots
- fix(test): normalize timestamps in notification scroll store snapshots
- fix(gui): fix notification scrolling and add proportional text scroll
- fix(gui): fix prompt item typing in GUI renderer
- fix(gui): update prompt views in-place to avoid transition animation
- refactor(ui): add generic render views for shared application UI
- wip: ui logic refactor
- refactor(filesystem): harden uploads and file previews
- Improve UI core reducer update flow
- chore(snapshots): update rpi snapshots for filesystem with normalized owner/group name
- fix(snapshot): address owner/group permission string difference in docker snapshots on github runner
- chore(snapshots): add rpi store snapshots for filesystem tests
- fix: move types used in annotations to top-level imports to fix pyright errors
- fix(web-ui): stop audio instantly by cancelling in-flight async decodes
- feat(rpc): multiplex gRPC event subscriptions to fix HTTP/1.1 connection limit
- feat(audio): implement gapless audio sequence streaming with global playback interruption support
- fix(web-ui): arrange notification action buttons in a proper grid
- fix(web-ui): truncate long tile labels instead of expanding grid
- fix(web-ui): make tile grid responsive on mobile screens
- fix(web-ui): prevent status bar and breadcrumb from scrolling off-screen
- refactor(filesystem): encapsulate file browser state into a dataclass and consolidate copy/move logic
- fix(audio): eliminate clicking artifacts and fix video playback speed
- fix: resolve all pyright type errors and ruff lint issues
- fix(filesystem): race condition in upload completion signaling
- feat(filesystem): add file/directory download via web UI
- fix(filesystem): race condition in file upload
- fix(filesystem): avoid force setting selector depth to zero
- fix(web-ui): support http endpoint for file upload
- fix(ubo-gui): change path look up priority for ubo-gui-client
- fix(gui): enable image viewer zoom/scroll from physical keypad
- feat(filesystem): add file upload capability via gRPC as chunks through webUI
- feat(filesystem): add audio & video playback capability to GUI and web UI
- feat(audio): add stop playback action/event and kill simpleaudio thread at shutdown
- wip: filesystem improvements and test
- fix: update GUI deploy script for isolated gui-client venv
- fix: pin all internal packages to TARGET_VERSION during updates
- chore(image): increase image size for desktop image
- fix: install ubo-gui-client in isolated venv during OTA updates
- fix: install ubo-gui-client in isolated venv during OTA updates
- fix(ci): disable attestations in manual publish workflow to fix 400 error
- fix(snapshots): update store snapshots reflect changes in infrared store/service
- fix: use PyPI JSON API for reliable sdist URLs and add skip-existing to publish
- fix: accept has_output_stream in headless send_command mock
- wip: allow user to register and replay IR keys with UI
- fix: run screenshot handler on Kivy main thread to prevent async loop deadlock
- fix(tests): increase subsequent screenshot timeout from 3s to 10s with retry
- fix(tests): improve Pi 4 test reliability with increased timeouts and retry logic
- fix(lint): fix minor lint issues
- fix(tests): address stability issue in wifi test flow
- fix: preserve gpiozero/lgpio modules across test cleanup to prevent GPIO busy
- fix: release display GPIO on exit and prevent Kivy logger recursion
- fix: release GPIO pin on keypad service cleanup to prevent busy errors
- fix: create GUI client venv with --system-site-packages for Pi runners
- fix: install GUI client in CI so integration tests can take screenshots
- fix: rename parameter to match FileLoader.get_filename signature
- chore: bump pyright minimum to >=1.1.408 across all subprojects
- fix: use cast instead of self annotation for ViewRenderer type mismatch
- fix: resolve GUI client typecheck errors in menu_central.py
- fix: add dynamic attribute access to EventDispatcher stub to fix CI typecheck
- refactor(wifi): remove hacky _return_to_connections, fix button index mapping, add navigation test
- refactor(camera): handle camera stop and pop actions inside reducer
- fix(docker): avoid starving fetch workers with event monitors
- fix: default microphone mute to True, fix view autorun and screenshot hash
- fix: stabilize test_services store snapshot determinism
- chore: update lock files
- chore: sync GUI venv in Docker/device tests, reduce pytest timeout
- refactor: rewrite test fixtures for subprocess GUI architecture
- fix(rpc): thread-safe queue operations and server lifecycle management
- refactor: improve GUI client for test and non-RPi environments

## Version 1.7.0

- feat(audio): add audio sample recorder and player, it can be used to quickly test audio input/output devices
- fix(system): make sure dnsmasq is stopped and disabled when not needed
- refactor(web-ui): request a redraw when connected (previously we were rendering a notification to force a redraw)
- feat(core): add raw image viewer
- fix(core): autorun objects when called directly, wait for the result of the function to be ready in the runner thread before returning it
- feat(file-system): open image files using the image viewer
- refactor(assistant): move constants of assistant service to a separate file
- chore: open app in macos with as an always-on-top window to have terminal behind it by default when stage manager is on and streamline development
- chore: fix minor issues in deploy script
- feat(assistant): enable video_out in our pipecat transport and implement image generation
- refactor(assistant): move rgb reactions to the is_listening changes to the reducer, previously implemented via autorun
- fix(audio): fix audio playback cut off when using pyaudio on non-rpi platforms
- feat(assistant): store state, actions and events as well use ui for selecting assistant engines
- refactor(assistant): implement `UboImageGeneratorService` which is a switch service to switch between available image generator services
- fix(assistant): improve pipecat service switch mechanism
- refactor(assistant): move selected service sync autorun functions from main.py to `UboSwitch`
- fix(core): improve force redraw mechanism to guarantee an immediate redraw
- feat(assistant): the assistant can now see the screen content of the pod's display on user demand
- chore(deploy): add deploy script to the ubo-assistant service
- fix(rpc): fix `get_class` not being able to find class names having acronyms in them like, `QRCodeInputDescription`
- refactor(rpc): introduce `AvailableInputDescription` so that rpc clients can send actions with different types of `InputDescription`, previosuly they could only impossibly send abstract `InputDescription` itself
- feat(camera): make camera service constantly report its input to the redux bus when viewfinder is open
- feat(assistant): implement tool call for providing camera-feed/display-content-feed to the llm
- refactor(assistant): improve the mechanism of applying `is_listening` changes to the input transport of the assistant client
- feat(keypad): add hold and unhold actions and use them to run assistant anywhere by holding the home key in
- chore: update to pipecat 0.0.84, fixing an issue in image generation flow
- fix(tests): disable external processes in `test_menu` as grpc does not load in it
- feat(assistant): add support for eleventh lab TTS
- fix(assistant): custom audio resampling to handle multiple input rates
- fix(assistant): move audio event subscriptions to start() to ensure task_manager is initialized
- feat(assistant): add secrets file monitoring to update providers on API key changes
- feat(assistant): add support for Deepgram STT engine
- feat(assistant): add Cerebras LLM integration
- chore(assistant): update wake word handling and visual indicators
- feat(assistant): add AssemblyAI STT engine
- feat(assistant): add Rime TTS engine support
- fix(keypad): fix KeyError issue of microphone mute button
- chore(assistant): seperate tool message from system prompt
- feat(camera): add camera backend with OpenCV and PiCamera2 for MacOS
- feat(camera): add UI for selecting camera index
- feat(assistant): add MCP server management with GUI
- chore(infrared): update codes for small remote
- chore(assistant): code clean up
- refactor(assistant): address lint and typecheck issues
- fix(assistant): bug related to mcp enable status sync
- fix(test): increase MAX_EXPECTED_EVENT_HANDLERS to 70
- fix(test): pyaudio and cv2 mocking issues
- chore(test): update test on device script
- feat(assistant): dynamically update MCP tools used by LLms
- feat(assistant): add support for on-premise Ollama with URL
- refactor(assistant): reduce initialization complexity to address lint issues
- feat(docker): add compose presets and registery path bug fixes
- feat(assistant): update UI after ollama, vosk, piper models are download
- fix(docker): path issues and duplicate monitoring events
- fix(assistant): add type hint for _services in UboSwitchService
- fix(lint): disable complexity check for fetch_image function
- fix(docker): check if composition directory exists for preset installs
- feat(assistant): show mic mute notification when triggered
- feat(assistant): add toggle listening action
- feat(infrared): add SKIP remote assistant toggle key
- fix(docker): improve docker status updates and sync
- fix(envoy): use configurable host for gRPC server in Envoy template
- fix(build): let latest ubo raw bindings package be used.
- feat(boostrap): add PCIe configuration to device setup
- fix(tests): update Docker service initialization flow
- refactor(assistant): migrate to universal LLM context and improve logging
- fix(assistant): improve service switching and tools management
- chore(assistant): update image request handling for pipecat 0.0.92
- fix(wifi): Address WiFi availability at first add action - closes #324
- chore(logging): add debug logging for hardware detection
- feat(docker): show progress for Docker image & composition pulls
- feat(assistant): optimize audio streaming with conditional subscription and zero-frame keepalive
- chore(audio): do not emit audio event when mic is muted
- fix(hotspot): ensure dhcpcd service is properly managed during boot and hotspot configuration
- chore(uv): update uv lock file
- fix(assistant): add back missing icon in speech recognition title
- fix(tests): increase initial wait in test_all_services_register
- docs(readme): update Kickstarter URL and add setup instructions for protobuf and web app
- feat(install): add audio system dependencies for PipeWire and PortAudio
- refactor(docker): replace get_full_image_path helper with full_path property
- refactor(docker): unify container and compose operations
- fix(tests): increase initial wait in test_all_services_register from 3 to 6 seconds
- refactor(docker): pass ContainerEntry object instead of ID to prepare_app and update_composition_metadata
- fix(update_manager): handle missing installation path in get_installed_versions
- fix(docker): enhance progress tracking with service-segmented calculation
- chore(assistant): use generic `data` param name when multiple items are provided by the selector
- fix(grpc): unsubscribe from event handler when grpc stream is closed to prevent memory leak
- fix(assistant): fix issue related to UI not being updated after vosk, piper, ollama models download
- chore(tests): improve pyaudio mocking
- chore(bootstrap): add comment lines for PCIe overlays
- chore(docker): refine Docker container image name matching logic.
- chore(assistant): remove anthropic from packages as it is not yet used
- fix(tests): increase stability retry attempts and wait in test_services
- fix(scripts): address dependency issue with test on device
- fix(docker): unified compositions added by webUI import or compose hardcoded presets
- chore(notification): change dismiss icon and background color
- fix(docker): remove composition directory with elevated privilege special send_command on Pi and double confirm with user.
- fix(ip): restart ping process if it dies
- fix(tests): increase stability wait parameters in test_root_menu_bad_state
- fix(tests): add Docker service readiness checks in test_all_services_register
- feat(display): add screen blanking with backlight control and inactivity timeout
- fix(display): change render skip condition from is_paused to is_blanked and remove unnecessary array copy
- fix(display): replace display-level blanking with Kivy overlay widget
- fix(display): disable screen blanking monitor during tests to prevent interference with screenshots
- fix(tests): set UBO_TEST_ENV environment variable for device tests and improve test result handling
- fix(display): replace time.time() with timezone-aware datetime for activity tracking and update test expectations
- refactor(display): move blank timeout constant from state to constants module
- feat(display): add configurable screen blank timeout with settings menu
- fix(tests): update test snapshots for display settings menu and state changes
- fix(display): wake screen and update activity on assistant voice actions
- fix(display): remove incorrect and redundant keypad wake handler in favor of existing reducer logic
- chore(typecheck): use specific Kivy graphics imports and add keypad state to type hints
- fix(ci): add GitHub API token to Packer build environment to prevent rate limiting
- fix(tests): add unique IDs to update manager notifications
- chore(snapshots): update docker combine_reducers_id in integration test result files
- chore(redux): pin redux version to 0.24.0
- fix(core): interleave action and event processing
- fix(system-manager): add users to sudo group which are created via GUI
- fix(speech-recognition): update UI after VOSK model is downloaded
- refactor(display): avoid inactivity checks when display is already blank
- feat(core): Add scheduler freeze detection and monitoring, enabled by `DEBUG_SCHEDULER`
- chore(ignore): add Claude-related files and directories to .gitignore
- fix(docker): prevent crash when selecting port items in app menu
- fix(ci): increase lite image size to 6.5GB
- feat(camera): add Arducam IMX519 driver install/uninstall and camera type persistence
- chore(snapshots): update store snapshots for camera driver install menu items and icons changes
- chore(uv): upgrade python-redux and piper-tts packages to the latest version
- chore(assistant): upgrade piper-tts for ubo-assistant
- fix(lint): addressing some lint issues
- fix(redux): use no binary package to include redux_pytest
- feat(eeprom): add FORCE_HARDWARE constant with full hardware eeprom data for development/testing
- fix(deploy): tolerate missing ubo process in killall during deploy
- fix(deploy): install pip deps by default, add --skip_deps escape hatch
- fix(speech): recreate KaldiRecognizer on non-RPi platforms to support macOS
- fix(speech-recognition): re-evaluate engine state after Vosk model download
- fix(speech-synthesis): use PiperEngine pattern to fix UI not refreshing after model download
- fix(ci/cd): upgrade codecov-action from v4 to v5

## Version 1.6.0

- refactor(docker): improve pihole config so that it works out of the box
- refactor(core:rpc): rename `generated` to `ubo_bindings`, we want to reuse that directory to create a separate python package for the rpc bindings, so that other services can use it without depending on the whole `ubo_app` package
- chore(web-ui): add lint command in `package.json` scripts
- build(bindings): add raw-bindings package
- fix(docker): use `127.0.0.1` instead of `GRPC_SERVER_HOST` as the docker container sometimes could not connect to the host ip
- feat(services): add a mechanism to run external processes as part of ubo services, these processes are supposed to communicate to the ubo-app via gRPC, they have their own installation script (`ubo-setup.sh` file in the service directory) and run in a separate virtualenv
- refactor(rpc): several improvements in rpc and store types, most importantly, avoid marking all fields as optional in proto files and remove `items` from `UboPageWidget`'s constructor
- refactor(audio): encapsulate audio sample data in the new `AudioSample` data structure, better support playing streaming sequence of audio sample by guaranteeing sequential playback and reporting when playback is done
- feat(assistant): add pipecat in a separate process
- feat(rpc): add secrets rpc service for querying secrets
- feat(core): add a mechanism for services to provide environment variables for their binaries
- refactor(assistant): use the new secret querying service to query google and openai credentials/api-key
- chore: run lint and typecheck for all sub-projects, fix lint issues in rpc and assistant sub-projects
- chore(assistant): move switch services for stt, llm and tts from `main.py` to their respective service files for the sake of better organization
- fix(audio): bug causing samples to have wrong number of channels in non-rpi environments
- refactor(assistant): add `UboOutputTransport`, a pipecat transport responsible for passing audio output chunks to ubo app to be played, compared to the old method of passing audio chunks in `UboTTSService` it has the benefit of aggregating messages and making sure they are played in the right order
- feat(rpc): add `subscribe_store` rpc to the grpc api for subscribing to store changes and `autorun` to `ubo_bindings` client as a convenience method for subscribing to store changes for clients like the `autorun` in the store of the main app
- feat(assistant): add openai setup logic
- feat(assistant): add segmented google stt pipecat service, to avoid paying for silence, normal google stt is still an option user can switch to in `UboSTTService`
- chore: migrate reducers to `match`/`case` syntax
- feat(assistant): introduce `AssistantStartListeningAction` and `AssistantStopListeningAction` for explicit control over pipecat listening state, assign keyboard's "v" key press/release to these actions
- docs: improve `README.md` with more details about installing web app dependencies
- feat: return unsubscribe function from streaming grpcs `autorun` and `subscribe_event` methods and use it in `ubo_input_transport` to unsubscribe from the audio events stream when it should not be listening instead of getting them and ignoring them
- refactor(audio): use an open `alsaaudio.PCM` for streaming audio in `play_sequence`
- fix(wifi): extend regex pattern to fix compatibility with some codes
- fix(infrared): set ir receiver device index correctly
- feat(rgb-led): add support for `rgb-led` ring on Pi 5
- fix(web-ui): bug related to `fileMap` in docker compose form
- fix(docs): correct wrong doc strings
- feat(infrared): trigger voice assistant with ir remote
- feat(assistant): show rainbow pattern on led ring when listening
- feat(keypad): make assistat listen when back key is pressed down on home
- feat(deploy): install service wheels after `scp` into device
- chore(assistant): updating `piper` and `pipecat` versions
- chore(docs): update `README.md`

## Version 1.5.0

- refactor(core): use the latest version of `python-redux` and override the `_create_task` method of our custom `Autorun` class to make sure async autorun tasks run in service threads of their respective services
- feat(speech-recognition): add assistant logic, report voice and text recorded since `ASSISTANT_WAKE_WORD` was detected until the `ASSISTANT_END_WORD` is detected, and add a menu item to enable/disable the assistant - closes #304
- feat(assistant): add assistnat service
- feat(speech-recognition): add intents for creating wifi connections and activating/deactivating the assistant
- fix(tests):`stability` not passing `attempts` to `wait_for`, making it basically wait forever
- refactor(core): do not default the log level of services to the `get_log_level`, use `INFO` as the default log level for services
- fix(core): logger not logging repeated primitive type instances in extra
- refactor(core): add optional `name` field to `create_task`, `coroutine_runner` and friends
- fix(core): fix some issues in rpc serialization of enums and lists in ubo-store objects
- refactor(web-ui): use rpc serialization instead of json for transferring data from web-ui server to its client, and add regular-expression to file inputs
- feat(core): add `AsyncEvictingQueue`, a queue that evicts the oldest item when it reaches its maximum size, it is to be used in sound processing for buffering
- refactor(audio): add `sample_speech_recognition` to `AudioReportSampleEvent` (renamed from `AudioReportAudioEvent`) to report audio samples in a format appropriate to be consumed by speech recognition engines
- refactor(speech-recognition): abstract the speech recognition engine interface with `vosk` as the first implementation of it - close #310
- refactor(speech-recognition): understand the assistant end phrase even when it is stated right after and in continuation of the speech
- refactor(core): add `ToThreadOptions` for the purpose of passing `callback`, `name` and `corountine_runner` to `ubo_app.async_.to_thread`, remove `ubo_app.async_.to_thread_with_coroutine_runner` as it is no longer needed
- refactor: reorganize secret keys and the name of constants holding them to be more consistent
- feat(speech-recognition): add google cloud as a speech recognition engine, add a menu item to select the speech recognition engine, and add a menu item to set the google cloud credentials - closes #311
- refactor(ci): drop dependencies jobs and put `uv sync` wherever needed, since `uv` is so fast compared to our old dependency manager `poetry`, it is not worth the effort to have a separate job for it
- fix(system-manager): better handle `None` output of handlers in response to `send_command`
- refactor: replace `default_factory` with `default` whenever possible so that `default_provider` can be used
- refactor(core): improve importing modules in service threads, making it almost identical to python environment, at the cost of patching `importlib._bootstrap._find_and_load_unlocked`
- refactor(speech-recognition): move the `BackgroundRunningMixin` and `NeedsSetupMixin` abstractions to the core as other modules can use them too
- refactor(core): add `mapper` to `read_from_persistent_store` to map the read string into the object, add support for enums in `UboStore.load_object`
- fix(core): switch to `packaging.version` for parsing Python package versions to ensure PEP 440 compliance instead of using `semver`
- refactor(assistant): add abstractions for assistant module extending engine abstractions in the core and reimplement the service based on these abstract base classes
- feat(assistant): implement google engine for assistant service using google cloud vertexai - closes #312
- feat(notifications): support unlimited notification actions with a "more" button for overflow
- refactor(core:input): generalize `ubo_input`'s api to allow more input methods
- feat(file-system): add `InputMethod.PathSelector` as a new input method, showing a file navigation menu to select a file or directory - closes #301
- feat(file-system): add file system operations copy, move, and remove - closes #300
- fix(wifi): hotspot initialization issue on bare Raspberry Pi, not able to interact with the pod to select the input method
- fix(web-ui): show a notification when web ui is connected, this is a workaround to emulate a redraw in the display render stream events in the bus

## Version 1.4.0

- test: improve test logs in the ci
- refactor(docker): since service setup functions are now run after reducers are initialized, we don't need to pass the signal for loading docker applications through the docker reducer
- refactor(voice): make the menu `Item` parameters like icon and background color, used to show it's selectable and selected/unselected reusable by putting them in `ubo_app/utils/gui.py`
- feat(services): add log level selection sub menu to each service menu and sync it with persistent storage - closes #164
- test(services): set limits for the number of registered listeners and event handlers after all services are loaded in `test_all_services_register`
- refactor(core): wait for all service threads to join before running cleanup functions for dbus connections and the logger
- feat(services): apply log levels set in service settings for each service using `logging.Filter`
- feat(ci): make the build job fail if grpc bindings are not up to date with code
- refactor(core): move pod-id generation logic to `set_pod_id` and "unseed" the seeded random after generating pod id
- refactor(services): make sure services do not do anything, including importing their `setup.py` which can potentially run code in its module scope, by moving `register_reducer(reducer)` write after reducer import, before `init_service` is imported
- chore(scripts): add `--index` for `device:` poe scripts, allowing deployment and tests on multiple devices without the need to constantly change `ubo-development-pod`
- chore: housekeeping, update dependencies, remove unused code, etc
- feat(infrared): add infrared service with settings menu to enable/disable propagating keypad actions as ir commands and receiving ir commands and translating them to keypad actions - closes #160
- refactor(speech-synthesis): rename `voice` service to `speech_synthesis` to make room for a separate `speech_recognition` service
- refactor(core): make `log_process` report errors for the service using `report_service_error` and some general housekeeping
- refactor(vscode): use data dir as reported by `platformdirs.user_data_path` to store downloaded assets like vscode binary
- feat(speech-recognition): add `speech-recognition` service with settings menu to download the vosk model and activate/deactivate the listener - closes #284
- refactor(rgb-ring): add `RgbRingSequenceAction`, add `as_command` to all `RgbRingCommandAction`s
- feat(speech-recognition): implement wake word detection, the wake word can be set with `UBO_WAKE_WORD` environment variable, the default is `hey pod` - closes #284
- chore(rpc): remove protobuf files and generated code from the repository, they are now generated in ci/cd pipeline and added to the package and iso files.
- refactor(speech-recognition): support multiple actions in an intent
- fix(core): update headless_kivy to the latest version, it should fix the glitches on the display and the web-ui - closes #275
- refactor(infrared): replace `adafruit-ir-remote` with `ir-keytable` to lower CPU usage and improve code compatibility
- fix(web-ui): add the missing read command for the file input values in html forms
- docs: update README.md to add instructions for generating protobufs, web static assets, and running typecheck
- refactor(core): use the new `StoreOptions.autorun_class` of `python-redux` to make sure they run in the service thread they were defined in - closes #286
- fix(audio): use `tenacity` for retry logic and add a one second delay between retries when playback fails
- fix(installation): gracefully handle missing file in sed command with || true - closes #281
- refactor(audio): make setter functions in audio manager try finding card index again and rebind in case of failure
- refactor(core): organize debug environment variables and add `UBO_DEBUG_PDB_SIGNAL` to settings menu of the gui and make debug flags set in the settings menu persistent
- refactor(speech-synthesis): remove piper model from repository and provide download menu item for it - closes #165
- fix(system): add an `asyncio.sleep` to the read loop to avoid high cpu usage
- refactor(system): allow `send_command` to stay alive and stream responses over time to the client, useful for infrared service for example
- fix(core): postpone touching `app_ready` signal file until all services' setup functions are done
- fix(audio): the volume bar sometimes not being in sync with playback volume
- feat(core): let the user upgrade/downgrade to any of the last three release versions, add a menu item in settings to enable beta upgrade/downgrade to beta versions - closes #260, closes 178
- feat(core): let the user activate a version among their installed versions in a sub-menu of the about menu
- refactor(core): refetch pypi index whenever user opens the about menu - with debouncing
- fix(core): use latest ubo-gui which adds bad-state-recovery for when menu-screen doesn't update - closes #235
- chore(ci): rename `ubo-pod` runner label to `ubo-pod-pi4` for clarity
- refactor(core): replace uuid4 with service path as the unique identifier of ubo services
- refactor(core): introduce `utils.dataclass.default_provider` and use it wherever we had that duplicated code for setting the default value of a dataclass field based on other fields
- refactor: replace all `ApplicationItem`s with the new `UboApplicationItem`, not storing the mutable `PageWidget`  classes in the store, an step towards implementing #261
- feat(file-system): add `file-system` service with readonly features like navigation through file-system, checking size/permission/owner/group of files and directories, and reading files - closes #299
- refactor: improve type stubs for kivy app by only providing stubs for pyx files and making `Widget` use correct `EventListener` base and fix type errors coming to surface
- refactor(core): make `get_eeprom_data` return a default value instead of `None` if there is an issue in procuring the data
- refactor(docker): remove sync wrapper functions around async actions and make the action directly async as it is run by `subscribe_event` and it supports async functions, general housekeeping for docker service
- fix: separate `has_output` and `has_output_stream` to fix the old `send_command` callers being broken with the new `send_command` implementation
- feat: add a menu item in settings for installing/reinstalling the wm8960 driver
- refactor: use `application_registry` in `OpenApplication` and `CloseApplication` actions and events to move towards avoiding mutable objects in the store bus as part of #261
- chore(installation): add some checks to the `install.sh` script to make sure it is run on a supported platform and with the right python version, also run parts of it conditionally based on the platform

## Version 1.3.0

- fix: remove dependencies of `publish` job of `publish_to_pypi` workflow
- fix: vscode binary now needs to be instructed about the location of the binary with `version use` sub-command - closes #217
- fix: image size being too big for the lite version of the raspberry os
- fix: restart avahi-daemon after the hostname is set in `ubo-system`
- feat: add support for `set`s and `dict`s for rpc api
- feat: `{{hostname}}`, as a template variable, will be replaced with the hostname of the device whenever used in `title` and `content` properties of a `Notification` instance or in the `text`, `picovoice_text` or `piper_text` properties of a `ReadableInformation` instance.
- refactor: minor improvements like add `volume` to `AudioPlayAudioEvent`, metric's `density` of kivy to `DisplayRenderEvent` and `DisplayCompressedRenderEvent`, some housekeeping in syntax, logs and ci/cd scripts
- refactor: to make it easier for other modules to interact with docker containers and compositions, there is now a store action for each interaction and now they run as side effects of those store actions dispatched to the store, instead of directly calling functions
- feat(web-ui): implement react web application for the web-ui service - closes #224
- refactor(web-ui): use mui dialogs for input demands - closes #224
- chore(web-ui): add linting and formatting to the web application code - closes #224
- refactor(web-ui): use webaudio for audio playback in the web application and add an unmute button - closes #224
- feat(web-ui): add side buttons layout, and handle swipe gestures for the web application - closes #224
- feat(web-ui): add dark-mode support for layout buttons and add color scheme switch buttons - closes #224
- fix(web-ui): provide input field for when there is no `fields` nor `pattern` in the `InputDescription`
- refactor(voice): upgrade `access_key` input to use the new `fields` value of the `InputDescription`
- refactor(web-ui): use the same mui interface in static server too (instead of jinja-rendered interface) and add action buttons for all status reported by server - closes #224
- fix(rpi-connect): use `with_state` of the latest python-redux version instead of `view` to avoid memoization of actions - closes #248
- refactor(core,audio,display,keypad,sensors): read and check content of eeprom to determine if a device/service should be initialized or not - closes #223, #closes #249
- fix(core): improve syntax of `str_to_bool`, removing all unnecessary `== 1` postfixes
- feat(core): implement services menu in settings for controlling services - closes #4, closes #226
- feat(core): store services configuration into and read them from the persistent store
- refactor: use the new subscriptions return value of the `setup` function for different services to report subscriptions so that the service manager can clean up the subscriptions when the service is stopped
- fix(core): remove the reference of the async task handle after it is done to avoid memory leaks
- feat(core): clean up status icons of a service when it stops
- refactor(tests): make different parts of code explicitly return their cleanup functions and make test_services wait until all services are completely loaded without any errors plus small improvements to logs
- chore(lint): update ruff to the latest version and update codebase to be compatible with it
- build(installation): remove the line in install.sh uninstalling `RPI.GPIO` as it is no longer needed with the latest release of adafruit-blinka
- build(installation): remove the raspberry pi's ssh daemon banner warning about setting a valid user
- refactor(core): make `subscribe_event` created in services, run the handler in the event loop of the service instead of the event loop of the main thread - closes #226
- refactor: add `ubo_app.colors` and move hardcoded color codes to it
- feat: add menu switch for service threads to enable/disable auto-run and auto-rerun of services - closes #227
- build(install): avoid swallowing stdout of the `pip install` command in the `install.sh`, lock onnxruntime to 1.20.1, related: <https://github.com/microsoft/onnxruntime/issues/23957>
- test: improve cleanup and add explicit wait for loaded services to unload at the end of `test_services` test
- feat(core): add a barrier for services after they register their reducer, they will pass it only when the rest of them have registered their reducer - closes #163
- refactor(core): replace `kivy.clock.Clock.create_trigger` as the scheduler of the store with a new in house implementation of a scheduler using `asyncio` running in a separate thread and multiple improvements in resource cleanup, test utilities to ensure tests are reproducible and don't fail randomly
- docs: add a section for adding new services, mentioning general patterns, to avoid common mistakes
- refactor(core): better handle circular references in formatting log messages
- fix(core): wrap `callback` call of the scheduler in `try` to avoid the scheduler stopping when an exception is raised in its thread
- refactor(docker): make docker container menus load even if `ip` service is not available
- test: mock `has_gateway` and better mock `send_command` to make it return `done` instead of `Connected` when the command is not `connection`
- refactor(core): use latest version of `python-redux` and `ubo-gui` and remove all `@mainthread` decorators for actions on the menu as `ubo-gui` now takes care of running them in the main thread itself
- fix(core): improve resource cleanup of service threads so that they can be restarted after being stopped
- refactor(core): defer attaching the main reducer to the root reducer using `CombineReducerRegisterAction` to avoid circular imports or sacrificing the purity of reducers.
- fix(core): add cleanup for gpio pins including display pins and run `gpiozero.devices._shutdown` as part of the cleanup process
- test: wait for scheduler to completely stop before stopping the kivy app to make sure no `kivy.clock.Clock` event gets scheduled after the app is stopped
- fix(core): add display cleanup for raspberry pi 4 as adafruit uses `RPi.GPIO` in pi 4 instead of `lgpio` which it uses for pi 5 and we already have a cleanup for it
- test: add `UBO_TEST_INVESTIGATION_MODE` to enable advanced and costly tools like recording stack-trace of `cell`s, generating dependency graph using `objgraph` and running pdb session when memory leak is found to better investigate memory leaks
- test: move all dbus custom interfaces in `ubo_app.utils.dbus_interfaces` and preserve it in test cleanup, this is due to sdbus having a hidden mapping of dbus interfaces to their implementations in the C code and it doesn't clean up the mapping when the interface is removed
- refactor: avoid using `Clock.schedule_interval` and replace it with `asyncio.sleep` in services needing to periodically run a function
- test: add `test_menu`, as the first in a category of tests purposed to reproduce rare and hard-to-reproduce bugs: these tests run a few times normally, but when `UBO_TEST_INVESTIGATION_MODE` environment variable is set, they repeat the expected reproduction steps thousands of times until the bug is reproduced, and then run a pdb session for investigation
- refactor(services): better error representation containing more content in a single page
- fix(sensors): explicitly set the `light_integration_time` for the light sensor - closes #269
- fix(core): add `task_runner` parameter to `async_.create_task` and use it with `async_.get_task_runner` in store event handlers instead of directly calling the task runner to make sure a reference to tasks are stored in the memory until they are finished, handle by `async_.create_task` - closes #247, closes #266
- chore: update pyright and fix/silent newly reported type errors
- fix(core): improve `has_gateway` utility function to ignore default routes with local scope - closes #251
- fix(display): decrease baudrate from 70,000,000 to 60,000,000 to avoid residual noise on the display - closes #236
- fix(web-ui): don't interpret keys pressed outside the `#web-app-root`, or keys pressed on `HTMLInputElement`, `HTMLTextAreaElement`, `HTMLSelectElement` and `HTMLButtonElement` as interactions with the pod
- fix(system): make system process completely exit when it's done so that systemd can restart it, the exit used to get blocked by the `check_connection` thread, also make it not exit simply because a client sends an empty datagram, the client may have crashed but system process doesn't need to exit - closes #272
- refactor(ip): remove python-ping package and the connection monitoring code in the system-manager, use system ping command instead, this is because none of the python packages providing ping functionality are actively maintained and ping command has the benefit of not needing to run as root, lowering the communication traffic between the system process and the main process - closes #267
- refactor(core): move setting gpio 17 to `config.txt` so that it happens on boot and remove it from `hardware_initialization`
- refactor(core): make the scheduler compensate for the time it took to run the last scheduled event, by waiting less time in the next scheduled event, also sync its frequency with the frequency of the display updates
- feat(core): handle system signal `USR1` as the signal to initiate `ipdb` only if `DEBUG_MODE_PDB_SIGNAL` is set
- refactor(system): improve the user experience of the reset button, add a pattern for restarting the app without killing it
- refactor(core): add unified API to access “current service” via thread-local, parent thread, or call stack
- refactor(core): better representation of errors in logs and service menus
- fix(ip): make sure the connection status is set to not-connected when ping is not generating any output
- refactor(services): avoid silencing caught exceptions in services by either reraising them so that they are caught and reported by the global exception handler or directly reporting them
- fix(audio): make audio run the `unbind` and `bind` sequence if the audio card is not listed by `alsaaudio.cards`
- fix(audio): replace wareshare repo with ubopod fork
- refactor(wifi): show wifi onboarding only on ubo-pod, and initiate the wifi input over hotspot on non-ubo-pods
- fix(audio): make sure `set_playback_mute`, `set_playback_volume` and `set_capture_volume` are applied on the audio card, even if audio manager is not initialized when these methods are called

## Version 1.2.2

- fix: temperature sensor is on 0x48, not 0x44

## Version 1.2.1

- fix: tenacity is now a production dependency
- chore: add pypi publish and automatic release github workflows

## Version 1.2.0

- chore: add `log_async_process` to log the output of an async processes in a notification if they don't run successfully
- refactor(core): housekeeping: rename `extra_information` to `qr_code_generation_instructions` in `ubo_input`, add `.tmpl` extension for extension files, use `textarea` for `LONG` input field type in web dashboard, rename `..._HOST` env variables to `..._ADDRESS`, use underscore thousand separators for big numbers in codebase
- feat(docker): support docker compositions and add a way to import `docker-compose.yml` files
- feat(docker): add instructions and icon for docker compositions
- refactor(core): rerender screen when rendering on the display is resumed like when returning from viewfinder to avoid artifacts
- refactor(docker): make composition menus responsive: showing spinner, etc
- fix: pass raw bytes to `DisplayRenderEvent` and `DisplayCompressedRenderEvent` to avoid encoding issues
- fix: add ".local" to hostname in users menus - closes #134
- fix: use stdout instead of stderr for reading rpi-connect process output - closes #174
- feat: hold update until the app creates a file signaling it is loaded - closes #177
- feat: setup a wifi hotspot for when the a web-ui input is demanded and the device is not connected to any network - closes #169
- feat: let the user upload directory content of the docker composition they are creating - closes #202
- feat: use `pod_id` as the ssid of the wifi hotspot
- feat: add dark mode for web-ui
- docs: update development documentation
- feat(web-ui): automatically run the wifi creation procedure when there is no ssid saved in the network manager and no default gateway is set - closes #214
- feat(web-ui): use captive portal in the hotspot started by web-ui - closes #211
- fix(core): an issue where a tuple of lists where passed as active_inputs instead of a list due to an unwanted comma - closes #212
- fix(core): high cpu usage due to the while loop going non-blocking when the ping raised an exception - closes #216
- feat(core): add a utility function to apply templates to filesystem based on a templates directory, while taking backups of the original files and another utility function to restore the backups
- fix(web-ui): run `iw wlan0 set power_save off` before running hotspot to avoid the soft block - closes #222
- refactor(ci): use new github runner arm images for building images
- feat(web-ui): add `ubo-redirect-server` service
- refactor(web-ui): add notifications for when starting/stopping the hotspot fails in the system manager
- refactor(web-ui): move starting/stopping of the required hotspot system services to the `ubo-hotspot` service (the more general version of the `ubo-redirect-server` service which runs the redirect server as its main process.)
- fix(core): uninstall RPi.GPIO after installing python packages in `install.sh` [related](https://github.com/adafruit/Adafruit_Blinka/issues/910) - closes #231
- fix(web-ui): avoid web-ui stop procedure being triggered when qr-code input is cancelled
- fix(system): run `time.sleep` for both branches of the ping loop (success and failure) to avoid high cpu usage of the system process
- fix(camera): avoid values read from qrcode being overridden by `None` values of alternative patterns - closes #230
- fix(wifi): wait a few seconds before creating the wifi connection if the provided input result has the input method `WEB_DASHBOARD` - closes #230
- fix(wifi): set `network_manager.wireless_enabled` for when hotspot is being turned off and also before creating a wifi connection and before connecting to a wifi network - closes #230
- fix(keypad,sensors): retry i2c initializations - closes #234
- fix(wifi): make `get_saved_wifi_ssids` return empty list in non-rpi environments

## Version 1.1.0

- chore: migrate from poetry to uv for the sake of improving performance and dealing with conflicting sub-dependencies
- feat(core): add colors to logs based on their level to make them more readable
- chore: use dynamic version field in `pyproject.toml` based on `hatch.build.hooks.vcs` and publish dev packages on pypi for all pushes to the main branch and all pull requests targeting the main branch
- chore: remove what has remained from poetry in the codebase
- refactor(core): avoid truncating or coloring logs in log files
- feat(web-ui): add web-ui service
- feat(web-ui): process input demands, dispatched on the bus
- feat(keypad): ability to use key-combinations, set key combinations for screenshot, snapshot and quit
- feat(web-ui): add `fields` in `InputDescription` with `InputFieldDescription` data structures to describe the fields of an input demand in detail
- fix(users): avoid setting user as sudoer when it performs a password reset
- feat(ip): use pythonping to perform a real ping test instead to determine the internet connection status instead of opening a socket
- feat(core): user can start/end recording actioning by hitting r, actions will be recorded in `recordings/` directory and the last recording can be replayed by hitting `ctrl+r` - closes #187
- feat(core): use new `SpinnerWidget` of ubo-gui to show unknown progress in notifications, and add `General` sub menu to `System` settings menu to host ubo-pod/ubo-app related settings, currently it has `Debug` toggle to control a debug feature of `HeadlessWidget` - closes #190
- feat(core): add recording and replaying indicators, avoid replaying while recording and vice versa, move keypad events to its own reducer as it has grown too big

## Version 1.0.0

- hotfix(users): do not mark the generated password as expired as it will cause boot failures as the os can't autologin into the ubo user when its password is expired
- hotfix(core): render blank screen on the display when `FinishEvent` is dispatched (makes sure display is clean after powering off)

## Version 0.17.1

- feat(display): add `DisplayCompressedRenderEvent` as a compressed version of `DisplayRenderEvent`
- feat(rpc): add reflection to rpc server, limited to root service, but good enough for health checking purposes
- refactor(rpc): preserve the order of fields of `oneof` declarations generated for `Union` types
- refactor(audio): convert `AudioPlayChimeEvent`s to `AudioPlayAudioEvent`s instead of directly playing the chime
- feat(rpc): add `UBO_GRPC_LISTEN_HOST` and `UBO_GRPC_LISTEN_PORT` environment variables
- fix(docker): make sure the `image_menu` view - used nested in an autorun - is re-called when ip addresses are provided

## Version 0.17.0

- feat(rpc): add a proto generator which parses actions and events files and generates proto files for them
- feat(rpc): add `rpc` service with `dispatch` method to let external services dispatch actions and events to the redux bus
- fix(core): check if items added by `RegisterRegularAppAction` or `RegisterSettingsAppAction` cause duplicate keys and raise an informative error if so
- refactor(core): truncate long log items for log level `DEBUG` or lower to avoid cluttering the logs
- refactor(tests): add a delay between initializing different services to make sure they always run in the same order
- feat(rpc): add `subscribe_event` to the rpc service to let external services subscribe to events - closes #1
- test: better tooling for debugging uuid generation in tests
- fix(rpc): deal with messages with no prefix_package meta field
- refactor(core): prepare `REGISTERED_PATHS` earlier for each service, so that import error messages are more meaningful
- fix(vscode): stop and uninstall vscode service when logged out and install and start it when logged in - fixes #114

## Version 0.16.2

- feat(display): add display service and put display content in the bus via `DisplayRenderEvent`
- fix(vscode): restart vscode process whenever a login/logout occurs
- fix(docker): avoid instantiating `RegisterRegularAppAction` in the reducer before service is loaded as it needs service to be registered

## Version 0.16.1

- feat(lightdm): set wayland as the default session for lightdm after installing raspberrypi-ui-mods
- refactor(core): rearange menus
- refactor(docker): move docker settings from docker menu in apps to docker menu in settings, and move all docker apps up to make them direct children of the main apps menu, rename main "Apps" menu to "docker" apps and "Apps" inside settings menu to "Docker"

## Version 0.16.0

- build(packer): remove /etc/xdg/autostart/piwiz.desktop to avoid running piwiz as we already set ubo user
- fix(core): keep a reference for background tasks created with `async_.create_task` to avoid them getting garbage collected and cancelled
- fix(lightdm): update the menu when installation is done
- refactor(lightdm): reorder settings menu and replace "utilities" with "desktop"
- feat(lightdm): show a notification when rpi-connect is started to inform user desktop should be installed for the screen sharing to work
- fix(lightdm): install raspberrypi-ui-mods instead of lightdm to activate wayland and enable rpi-connect screen sharing
- test: fix an issue in tests which caused minor random store state changes, ruining snapshot assertions
- test: add vscode and rpi-connect services to `test_all_services` test
- refactor(housekeeping): improve store imports
- feat(store): add `DispatchItem` and `NotificationDispatchItem` as convenience `ActionItem` subclasses to dispatch actions and events
- feat(users): add `users` service to create, list, delete and change password of system users
- feat(ci): add `ubo-pod-pi5` to the list of github runners for `test`, also use it for `dependencies` and `type-check` jobs
- refactor(core): improve update-manager to be event driven
- feat(core): add `UBO_ENABLED_SERVICES` to complement `UBO_DISABLED_SERVICES` in controlling which services should load
- refactor(vscode): make it regularly read vscode status from its command line interface every second

## Version 0.15.11

- fix(notifications): notifications not getting closed nor updated

## Version 0.15.10

- refactor(core): use `dpkg-query` instead of `apt` python api as loading `Cache` in `apt` is slow and use it in docker service
- refactor(system): add response for docker commands and service commands
- feat(lightdm): add installation options for lightdm package
- refactor(notifications): update the `NotificationWidget` when it is visible and a new notification with the same id is dispatched

## Version 0.15.9

- build(packer): set `autologin-user` to `ubo` in `/etc/lightdm/lightdm.conf`
- feat(core): improve update notification for phase-2 of the update process and add a spinner on top-left
- fix(core): avoid side-effects after `FinishEvent` is dispatched.

## Version 0.15.8

- fix(wifi): improve the logic of wifi onboarding notification
- feat(core): add base image to `/etc/ubo_base_image` and about page

## Version 0.15.7

- refactor(core): general housekeeping, improve resource management in runtime and test environment, minor bug fixes
- build(core): update dependencies to their latest versions

## Version 0.15.6

- fix(audio): add a recovery mechanism for audio service to rebind the sound card if it is not available - closes #83
- fix(voice): remove the gap between sentences
- fix(core): change the power-off menu item icon - closes #151
- refactor(core): migrate `ubo_app/services.py` to `typings/ubo_handle.pyi` as it was only providing types
- fix(core): make sure app exits gracefully before shutdown/reboot and atexit callbacks run - closes #150
- refactor(core): kill the app (so that it restarts) when the reset button is pressed for 0.5 seconds or more and reboot the device when it is pressed for 3 seconds or more - closes #116
- fix(vscode): after login with vscode, the gui now goes back to login code page - closes #143
- fix(core): updating items of the pages after the first page, not being reflected on the screen - closes #149
- feat(rpi-connect): implement `rpi-connect` under `Remote` menu - closes #139
- fix(core): update manager downloads the latest `install.sh` and runs it to do the update - closes #152
- feat(core): add signal management for ubo_app process - closes #156
- fix(core): use fasteners read-write lock implementation for the persistent store - closes #158
- feat(core): improve the user experience of update-manager by making it more verbose about the current state of the update progress - closes #153

## Version 0.15.5

- feat(notifications): add `progress` and `progress_weight` properties to `Notification` object and show the progress on the header of the app
- feat(core): show the progress of the update using the new `progress` property of the `Notification` object
- fix(camera): render the viewfinder on the display even if the display is paused - closes #78
- refactor(core): make the power-off menu, a sub-menu with power-off and reboot action items - closes #123
- fix(core): headed menus not showing the first item in the list - closes #144
- refactor(system): generate the hostname of the device based on a hash of its serial number
- feat(core): show hostname of device on the home page - closes #128
- feat(core): long-pressing the reset button for 3 seconds or more reboots the device - closes #116
- fix(keypad): keypad becoming unresponsive if a key was pressed while the app was loading - closes #118
- fix(camera): closing the camera viewfinder will close the picamera instance so that it can be used again
- refactor(core): use python-fake for faking
- refactor(tests): wait for wifi status icons in `test_wireless`
- refactor(core): move `ubo_app.utils.loop` to `ubo_app.service` and add service properties like `service_id`, `name`, `label`, etc as module level variables to it
- refactor(core): make `UboModuleLoader` to keep a weakref of the module in its cache instead of an actual reference
- refactor(core): use the new `key` property of ubo-gui `Item`s to keep opened menus open when something changes in the parent menus - closes #145, closes #146, closes #147
- fix(core): make sure logs are set up after reading environment variables and before starting the app
- feat(keypad): add epoch time to keypad actions and events in `time` field
- feat(voice): add piper engine to voice service as the default engine and a menu to select the engine - closes #120
- refactor(notification): add `NotificationExtraInformation` with `text`, `piper_text`, and `orca_text` to replace the simple strings passed to `extra_information` field of the `Notification` object
- refactor(audio): rename sound service to audio service
- refactor(audio): drop `pyaudio` and use `simpleaudio` for playback
- feat(core): setting `DEBUG_MODE_MENU` environment variable to truthy values will show a representation of the menu in the logs whenever the current menu is changed
- fix(ip): close sockets opened for testing the internet connection - closes #126

## Version 0.15.4

- fix(core): add `rpi-lgpio` to dependencies to make the LCD work on RPi5
- fix(core): add `dtoverlay=spi0-0cs` to `/boot/firmware/config.txt` to make the LCD work on RPi5
- refactor: general housekeeping, improving typing, linting, resource management, etc
- fix(notifications): avoid auto-closing notifications shown in the notification center
- feat(camera): fail-proof the camera initialization when no camera is connected
- fix(ci): run typecheck on ubo-pod to avoid missing packages
- fix(core): move hostname generation code from `bootstrap()` to `setup()` - closes #141
- build: update bookworm images to the latest version 2024-07-04

## Version 0.15.3

- refactor: update to the latest version of `headless-kivy` and migrate its hardware related code to this codebase
- refactor(sensors): migrate initialization of i2c sensors out of the read function so that it happens once
- fix(system): disable led-ring in RPi5 as it is not supported yet

## Version 0.15.2

- feat: make tests running on an ubo pod visible on its screen

## Version 0.15.1

- refactor: rename "Update Code CLI" to "Redownload Code" - closes #117

## Version 0.15.0

- refactor: wireless flow test is complete, during this process debugging and refactoring is done in different parts of code as the issues were found - closes #52
- feat(core): make file handlers in logging `RotatingFileHandler`s
- feat(tests): add `ChooseMenuItemByIconEvent`, `ChooseMenuItemByIndexEvent`, `ChooseMenuItemByLabelEvent` helper events to be used in tests
- feat(tests): a `setup.sh` in `tests` directory or any of its parent directories is sourced before running tests
- feat(tests): add `wait_for_menu_item` and `wait_for_empty_menu` fixtures

## Version 0.14.3

- feat(tests): add `pyfakefs` to mock filesystem in tests
- feat(tests): add `set_persistent_storage_value` to app fixture
- feat(tests): add `initial_wait`, `attempts` and `wait` parameters to `stability` fixture
- fix(vscode): no longer schedule a status check for vscode every 5 seconds, it now only checks the status when the it runs a command using vscode, one second after running the command and 4 seconds after that
- ci(github): fix release workflow not including assets

## Version 0.14.2

- fix(vscode): show a success notification when the login process is completed instead of when the service runs #96
- refactor(vscode): add name of the vscode instance to the sub heading of the vscode menu when it is running
- fix(vscode): set a timeout for vscode commands - closes #101
- feat(docker): dedicated menu for logging out of registries
- fix(notifications): notifications aren't dismissed when the back button is pressed - closes #104
- fix(voice): update the status message in the voice setup page when the access key is set/cleared - closes #105
- fix(camera): back button in the camera viewfinder doesn't cancel the parent application/menu - closes #106
- fix (vscode): schedule vscode status check using `kivy.clock.Clock` instead of `asyncio` - closes #101

## Version 0.14.1

- fix(docker): handle the case when ip interfaces are not initialized yet
- fix(vscode): show an indicator when it is pending url generation
- fix(core): avoid multiple initial overlaying frames #91
- feat(core): pressing the home button navigates the user to the home page #84
- refactor(wifi): change the onboarding notification messages and make voice service load before wifi service by changing its priority #88
- fix(core): use latest version of headless-kivy-pi to avoid the static noise shown before the first frame is ready to be rendered #86
- build(bootstrap): set `UBO_SERVICES_PATH` to `/home/{{USERNAME}}/ubo_services/` in the service file so that user can easily add their custom services
- fix(voice): remove "clear access key" item when access key is not set #97
- fix(voice): update pvorca to 2.1.0 as they suddenly yanked 1.4.0 in pypi #103
- refactor(vscode): flatten vscode menu items into its main menu #102
- feat(vscode): show a notification with chime and led feedback when VSCode successfully logs in #96
- feat(ip): make the internet icon red when there is no connection #95
- fix(docker): remove ngrok dashboard url from `qrcode_input` prompt message #90
- fix(core): update ubo-gui to the latest version to align menu items with the physical buttons - closes #93
- refactor(docker): update ngrok extra information text messages - closes #100

## Version 0.14.0

- feat(wifi): the wireless onboarding suggestion notification is shown when the device is not connected to any network and it hasn't been shown earlier #71
- feat(notifications): `actions` of `Notification` object are respected and are actually shown in the notification, their type is inheriting the original `ActionItem` and adds `dismiss_notification` boolean to it
- feat(tests): stability fixture saves all the snapshots and writes them to the filesystem if it ever fails
- feat(core): setup error handler for event loops, previously errors happening in event loops were silence
- refactor: all `asyncio.create_subprocess_exec` calls now redirect their `STDOUT` and `STDERR` to `DEVNULL` or `PIPE` to avoid noise in output
- fix(qrcode): qr code sets its state correctly after back button is pressed on it
- fix(docker): qr code output for exposed ports doesn't bundle ip addresses of the device in a single entity, instead a separate qr code is generated for each ip
- refactor: notifications and qr-code prompts now show short messages in their front page and long messages in their extra information section #80
- refactor(wifi): reuse `qrcode_input` instead of the old manual way of taking input from qr code
- feat(qrcode): `qrcode_input` accepts an `extra_information` parameter and passes it to the prompt notification
- feat(notification): add an `on_close` callback to the `Notification` object, called when the notification is closed
- feat: add `OpenApplicationEvent` and `CloseApplicationEvent` events
- feat(voice): automatically remove invalid characters not readable by picovoice from the text to be read so that those characters can still be visible in the text
- build(installation): set `XDG_RUNTIME_DIR` in `bashrc` to make interacting with user `systemd` services easier
- fix(vscode): remove timestamp from state #79

## Version 0.13.5

- feat(vscode): add vscode tunnel support: users can download the cli binary, login, install the service and see the tunnel url as qr code #17

## Version 0.13.4

- build(development): add `Dockerfile`s for development and testing
- docs(development): instructions on setting up development environment and running tests

## Version 0.13.3

- refactor(core): reorganize settings menu #69
- refactor(style): add icons to menu titles
- refactor(core): make pagination more obvious #69
- refactor(core): render the next and previous menu items in place of footer/header when there is such item #76
- fix(notifications): scrollbar doesn't wrap around when scrolling up anymore

## Version 0.13.2

- build(bootstrap): generate a semi-unique id for the device and use it as its hostname, this is to reduce the risk of collision in the network #70
- refactor(ssh): show hostname in the notification of the successful account creation #70
- refactor(ssh): avoid letters I, i, l and O in the generated password #70

## Version 0.13.1

- feat(wifi): use voice action to read the scan hint (instead of mehrdad's voice)
- feat(camera): render a box in viewfinder for the QR code to be scanned #23

## Version 0.13.0

- feat(core): organize settings in four different categories of connectivity, interface, system and apps
- feat(core): parse pronunciation hints in notification's extra info and render them as normal text while passing them to picovoice (used for pronunciation of ssh for example)
- feat (core): add shortcut `s` to write a json dump of the store into `snapshot.json`
- feat(core): add dill package and use it for pickling complex datatypes
- feat(core): add secrets module to abstract storing, recalling and removing secrets
- feat(core): add persistent_store module to abstract storing and recalling store elements
- feat(voice): use the new secrets module to save and load picovoice access key
- feat(docker): use the new secrets module to save and load passwords of different registries
- feat(docker): use the new persistent_store module to save and load docker registry to username mapping
- feat(sound): use the new persistent_store module to save and load playback volume, capture volume, and their mute state

## Version 0.12.7

- feat(notification): make the extra information screen scrollable
- build(bootstrap): add `dtoverlay=gpio-fan,gpiopin=22,temp=60000` to `/boot/firmware/config.txt` to make the fan run if CPU temperature passes 60℃ #64
- fix(audio): run the original `install.sh` script of `wm8960-soundcard` to make the audio work #53
- build(packer): mount the first partition of the image in `/boot/firmware` instead of `/boot` to be compatible with the new linux kernel
- ci(github): download and cache images as it is the slowest part of the build
- feat(sound): `SoundPlayAudioEvent` action for playing an audio sample with type of `Sequence[int]`
- feat(voice): add new service voice with `VoiceReadTextAction`, it uses orca service from picovocie to read text with human voice
- feat(notification): read the extra information of the notification when opened
- feat(ssh): force password change after first login for temporarily created accounts

## Version 0.12.6

- feat(core): notifications now can have an optional `extra_information` field which will cause the notification widget to render an info icon which opens a separate screen to render the extra information
- fix(docker): open_webui now runs in its own network as `hostname` and `network_mode` can't be used together #63
- refactor(keypad): reduce complexities
- feat(keypad): dispatch release actions `KeypadKeyReleaseAction` #39
- fix(keypad): dispatch the state of mic key when keypad service initializes #1

## Version 0.12.5

- fix(notification): avoid passing color components bigger than 255
- feat(ssh): show an error message if anything goes wrong during creating temporary account instead of crashing
- fix(keypad): return from `key_press_cb` if no input is changed
- fix(docker): pulling images is now done with `client.images.pull` #63

## Version 0.12.4

- build(packer): disable userconfig service
- feat(ssh): move username and password to the header of notification so that they render bigger
- fix(system): don't close socket connection after writing the response, client already takes care of closing the connection

## Version 0.12.3

- build: use latest images - 2024-03-15 - of RPi as base images
- feat(core): read serial number from eeprom and add it to sentry reports
- feat(core): add screenshot action (triggered with `p` key)
- fix(keypad): make keypad compatible with kernel 6.6 by using gpiozero
- refactor(core): add `shutdown` method for service threads and worker threads to gracefully cancel async jobs instead of immediately terminating event loops
- refactor(core): remove `_run_in_executer` from async utilities
- refactor: use `logger.exception` in exception handlers
- ci: use latest versions of ruff and pyright

## Version 0.12.2

- feat(lightdm): add lightdm service
- build(packer): disable lightdm service by default
- fix(sound): try restarting `pulseaudio` every 5 seconds when it is not ready (it may be not available in the first boot of desktop image at least)
- refactor(ssh): use our own `monitor_unit` utility function and drop `cysystemd`
- ci: set `SENTRY_RELEASE`
- feat(system): setup sentry for `system_manager`
- refactor(core): `send_command` is now an async function utilizing `asyncio` streams

## Version 0.12.1

- feat(system_manager): commands for starting/stopping/enabling/disabling services
- feat(ssh): menu items for starting/stopping/enabling/disabling ssh service
- feat(ssh): monitor ssh service and update menus accordingly
- refactor: move all system-dependent preparations to `setup.py` to be reused in runtime, tests, etc (currently mostly mocking modules for macOS)
- refactor(bootstrap): move bootstrap from `ubo bootstrap` to its own binary `bootstrap` to keep its runtime isolated and avoid unintended side effects
- fix(ci-cd): expand the size of the filesystem for the default image as it was running out of space during the build process and add `apt-get upgrade`

## Version 0.12.0

- feat(core): add `qrcode_input` utility function to let developers easily take input using qrcode through camera, wireless flow now also uses this function, in dev environment it reads the text from `/tmp/qrcode_input.txt` instead
- feat(docker): add `environment_variables` and `command` to image description, both allowing functions as their values, these functions get evaluated when the image is being created
- refactor(core): improve `load_services` so that `ubo_handle.py` files are enforced to be pure and can't import anything, services can start importing once their thread is started.
- fix(image): add `apt remove orca` to image creation scripts #48
- fix(image): resolve the issue of audio driver installation #53
- refactor(test): stability fixture now stops after 4 seconds
- feat(test): introduce `UBO_DEBUG_TEST_UUID` environment variable for tracking the sequence of uuid generations in the tests, it prints the traceback for each call to `uuid.uuid4` if it is set
- fix(wifi): change `_remote_object_path` to `_dbus.object_path` for sdbus objects #57

## Version 0.11.7

- refactor(style): update `ubo-gui` to the latest version and set placeholder for all menus

## Version 0.11.6

- chore(debug): setup sentry for error tracking

## Version 0.11.4

- feat(docker): add ngrok service (currently serves port 22 with no auth token)
- refactor(style): update `ubo-gui` to the latest version and change all icons to use nerd font icons
- refactor(services): change the loading order of the services
- feat(ssh): add ssh service to create and remove temporary ssh target users
- fix(server): it would miss commands coming together in a single packet, now it waits for the next packet if the current packet is not a complete command and it doesn't miss extra commands in the packet if it has multiple commands.

## Version 0.11.3

- test: add wireless flow test, work in progress
- refactor(services): add `init` parameter to `register_service`
- chore(test): generate and collect screenshots in GitHub workflow
- refactor(test): make the return value of `wait_for` reusable
- refactor(test): organize fixtures in different files
- feat(test): introduce `load_services` and `stability` fixtures

## Version 0.11.2

- chore(test): improve snapshot tests to detect extra/less snapshots too
- chore(test): better organize snapshot results in sub-directories
- chore(test): collect mismatching snapshots (store and window) in GitHub workflow
- chore(test): add `--override-window-snapshots` to `pytest` to intentionally override window snapshots when they have changed
- chore(test): add `--make-screenshots` to `pytest` to create window screenshots to help find the differences visually
- chore(test): monkeypatchings for dynamic parts of the app to make tests consistent
- refactor: general improvements in the codebase to address issues found during writing tests
- chore: add badges to `README.md`
- chore: add `Dockerfile.dev` for development, it helps to build consistent screenshots in macOS

## Version 0.11.1

- chore(test): set up testing framework with initial examples
- chore(test): set up snapshot test helper to compare screenshots of different stages of tests with previous successful tests using hashes

## Version 0.11.0

- feat: add ollama and open-webui docker images
- feat: render a qrcode for each ip x port combination of a container
- feat: add `UBO_DOCKER_PREFIX` to help pull docker images from local registries during development
- feat: let images depend on eachother's ip address to let semi composition
- feat: read the state of all relevant containers during initialization and update the store accordingly
- feat: add `--restart=always` for all containers, in the future we will make it customizable.
- chore: add python-dotenv and read `.env` and `.dev.env` files during initialization
- chore: update to latest version of ubo-gui and headless-kivy-pi

## Version 0.10.7

- chore: split asset files bigger than 2GB in the release into chunks of 2GB.
- refactor: general housekeeping

## Version 0.10.6

- fix: wireless module now has sufficient privileges

## Version 0.10.5

- chore: setup git-lfs for audio files

## Version 0.10.2

- chore: create ubo images for main branch based on lite, default and full versions of raspberry os in GitHub workflow
- chore: create GitHub release for main branch in GitHub workflows

## Version 0.10.1

- chore: GitHub workflow to publish pushes on `main` branch to PyPI

## Version 0.10.0

- chore: add integration GitHub workflow to check lint, typing and build issues
- refactor: address all lint issues and typing issues

## Version 0.9.9

- feat: add `monitor_unit` utility function to monitor status changes of systemd units
- refactor: make docker service mostly event-driven

## Version 0.9.8

- hotfix: wait for lingering process to finish and retry usreland `systemctl --user daemon-reload` if needed
- hotfix: the `install_docker.sh` script now runs if an optional flag is set for bootstrap command

## Version 0.9.7

- fix: audio for when pipewire is installed
- fix: set permission for ubo user to disconnect wifi connections
- refactor: setup ubo as a lingering user and migrate ubo-app service from a system wide service to ubo userland service still starting after boot
- feature: ability to customize installation process with environment variables:
  - UPDATE: used for when ubo is installed and it should be updated to the latest version
  - ALPHA: installs latest version, even if it's an alpha version
  - WITH_DOCKER: installs docker service

## Version 0.9.6

- feat: add socket connection (volume bind) for portainer

## Version 0.9.5

- feat: expose all ports of containers and show the ports in a sub menu
- feat: option to remove a container without removing its image

## Version 0.9.4

- hotfix: provide `$USERNAME` environment variable for `install_docker.sh` script

## Version 0.9.3

- hotfix: postpone adding `ubo` to `docker` group for when `docker` is installed

## Version 0.9.2

- refactor: upgrade `ubo-led` service `ubo-system` service as a general service to take care of system tasks needing root access
- feat: use `ubo-system` to install and run docker service
- chore: add `--bootstrap` option to `deploy` script, it basically runs `ubo bootstrap`

## Version 0.9.1

- fix: load a module from nested packages into nested packages

## Version 0.9.0

- feat: add docker service to manage docker images/containers
- feat: add `UBO_LOGLEVEL` and `UBO_GUI_LOGLEVEL` environment variables
- feat: add `run_in_executor` to run non-coroutine (non-async) blocking functions without blocking the ui

## Version 0.8.9

- fix: modules loaded in services now get executed only once, avoiding registration of redundant subscriptions and listeners

## Version 0.8.8

- hotfix: remove a dangling whitespace in `install.sh`

## Version 0.8.7

- feat: add `ubo-pulseaudio.service` to take care of keeping pulseaudio up
- refactor: make sound service work with or without pulseaudio installed
- refactor: organize system related codes and assets

## Version 0.8.6

- fix: enable i2c and spi using `raspi-config` in `install.sh`
- fix: reboot after installation (needed for audio driver)
- fix: add user to netdev group in `install.sh`
- fix: install `python3-picamera2` and `python3-dev` debian packages in `install.sh`
- fix: blank screen when app is closing due to external signals
- fix: improve polkit rule to let user do wifi scan

## Version 0.8.5

- feat: add `sensors` service with temperature and light
- feat: show temperature and light values in the footer
- refactor: organize order of loading of services

## Version 0.8.4

- refactor: housekeeping - better organize `/ubo_app/store` in directories
- feat: automatically run update check whenever about menu is opened with a throttling of 10 seconds

## Version 0.8.3

- feat: introduce notification ids as a means to avoid duplicated notifications
- fix: don't show expired notifications
- feat: add a convention for notification ids and status icon ids in `README.me`

## Version 0.8.2

- feat: blank screen when turning off the device, as backlight has a pull up and turns on after devices is turned off

## Version 0.8.1

- feat: power off button now turns off the screen and actually powers off the device

## Version 0.8.0

- feat: update menu showing current version and a button to update ubo-app
- feat: add update system service to automatically install an update in boot time if it is already downloaded
- feat: add install script
- feat: setup polkit to let `ubo` user `reboot` and `poweroff`
- refactor: improve `deploy.sh` so that it hasn't a hardcoded username
- feat: assume the package is installed in `/opt/` instead of `/home/pi/`
- refactor: move service related files in `store/` to `store/services/`
- refactor: update to latest versions of `ubo-gui` and `python-redux`

## Version 0.7.14

- refactor: make `create_task` functional for the main application just like its services

## Version 0.7.13

- feat: #16 add volume chime
- fix: #16 set the default pulseaudio device to "wm8960-soundcard"

## Version 0.7.12

- fix: #16 use a logarithmic scale for volume

## Version 0.7.11

- feat: #16 connect to the audio controller, play chimes for notifications

## Version 0.7.10

- feat: #15 add `rgb_ring` service and use it for notifications

## Version 0.7.9

- feat: #11 add notification for wifi deletion

## Version 0.7.8

- feat: add notifications service and use it for wireless connection creation

## Version 0.7.7

- refactor: housekeeping - update dependencies, migrate menu data structures to `Immutable`, improve typings, organization

## Version 0.7.6

- style: optimize footer space so that it can show 7 icons

## Version 0.7.5

- feat: add `ethernet` service to show ethernet status in a status bar icon
- refactor: move `Fake` class from wifi service to ubo_app for the sake of reusability

## Version 0.7.4

- feat: use redux store for ip service so that other services can use its state
- refactor: use `Sequence` type instead of `list` type whenever it is enough

## Version 0.7.3

- refactor: use `socket` instead of `pythonping` to reduce dependencies and make things work without root access
- fix: correct the priority of the icon of the ip service

## Version 0.7.2

- docs: write `README.md` with installation and usage instructions
- refactor: remove the leftovers of the action/event payloads

## Version 0.7.1

- feat: check and update status icons of ip and wifi services
- feat: introduce `UBO_DEBUG` environment variable to control the state of debug logs/utilities

## Version 0.7.0

- refactor: remove all `...Payload` classes as `Action`s and `Event`s have no other fields other than payload due to `type` being obsolete in this implementation
- refactor: utilize debouncer package in wifi service to listen to and debounce dbus events
- refactor: improve responsiveness of wifi connection page

## Version 0.6.2

- fix: avoid dbus connection getting stale
- style: housekeeping - address as many lint errors as possible

## Version 0.6.1

- feat: add `ip` service to show ip addresses of different interfaces of the device

## Version 0.6.0

- refactor: rewrite wifi service using `sdbus_networkmanager`
- refactor: update with the latest features of the latest python-redux version

## Version 0.5.1

- feat: add `install_service` command line argument to setup systemd service
- feat: add `VERBOSE` log level to logging
- feat: add `--run` to deploy script, it doesn't run the app without this option anymore

## Version 0.5.0

- refactor: make each service run in its own thread
- fix: weird behavior in RPi's Python, not respecting `submodule_search_locations`

## Version 0.4.4

- chore: directly add headless-kivy-pi as a dependency

## Version 0.4.3

- feat: add wi-fi service and wi-fi flow

## Version 0.4.2

- feat: add camera service
- feat: add camera live viewfinder (bypassing all the Kivy rendering procedures for the sake of performance)

## Version 0.4.1

- refactor: use latest version of `python-redux` in which `type` field is dropped from actions and events

## Version 0.4.0

- refactor: read `ubo_service_id` and `ubo_service_name` from `__init__.py` file of the service
- feat: let services import files from their directory (either by `from .` or `from __ubo_service__`)

## Version 0.3.7

- feat: make `dispatch` always run its actions/events in UI thread

## Version 0.3.6

- refactor: improve and simplify `pyproject.toml`

## Version 0.3.5

- refactor: use latest features of ubo-gui to better connect the main menu to store

## Version 0.3.4

- feat: implement the sound store and connect it to the volume widget and mic button

## Version 0.3.3

- chore: add logger

## Version 0.3.2

- refactor: move wifi icon registration to its service

## Version 0.3.1

- chore: add deploy script

## Version 0.3.0

- feat: implement app registration logic and tools
- feat: add wifi app

## Version 0.2.1

- feat: loading services dynamically from 'services' directory and direcotires specified in `UBO_SERVICES_PATH`
- feat: implement keyboard and keypad services
- feat: implement main store handling main menu events

## Version 0.1.1

- refactor: make it pip-friendly

## Version 0.1.0

- feat: implement a simple version of redux
