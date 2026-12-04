# RGB Ring Service (`040-rgb-ring`)

## Overview

The RGB Ring service drives the device's NeoPixel LED ring. Other services express *intent* by
dispatching high-level ring actions (pulse, blink, spinning wheel, progress wheel, fill, rainbow,
set-all, brightness…); the reducer turns each into a text command string, emits it as an event, and
`setup.py` forwards that command to the privileged LED daemon over `send_command`. The service is
effectively a **command compiler + hardware bridge**.

It loads in the `040-` tier (peripherals, alongside `040-sensors`), after core/network so it can
give boot feedback (a startup pulse) once the store is up.

See [`docs/architecture/UI_REDUX_ARCHITECTURE.md`](../../../docs/architecture/UI_REDUX_ARCHITECTURE.md)
for the store/action/event model.

## Files

| Path            | Purpose                                                                          |
| --------------- | ------------------------------------------------------------------------------- |
| `ubo_handle.py` | Registration (`service_id='rgb_ring'`); registers the reducer, calls `init_service()`. |
| `setup.py`      | Runtime: EEPROM gate, `RgbRingCommandEvent` subscription → `send_command`, brightness autorun, persistence, boot pulse. |
| `reducer.py`    | Pure reducer: maps command actions → `RgbRingCommandEvent`; tracks `is_busy`, the brightness mode and the manual level. |
| `brightness.py` | Pure `effective_brightness()` returns a *perceived* level: Default → 1.0, Manual → the user's level, Auto → room lux (log scale, 2% when dark) capped at 30% from midnight to 07:00. `to_pwm()` maps it to the LEDs' duty cycle with gamma 2.2, floored at 1/255, the dimmest step the 8-bit channels show. |
| `menu.py`       | Settings → Hardware → LED Ring: mode selection menu and the Up/Down adjust page. |
| `ambient.py`    | Mirrors the daemon's lit/dark stream into `is_lit` and trusts a light reading only after 2 s of darkness. |

Store types: [`ubo_app/store/services/rgb_ring.py`](../../store/services/rgb_ring.py) — this module
holds the whole action vocabulary (each action's `as_command()` builds the daemon command line).

## State

Slice: `state.rgb_ring` — [`RgbRingState`](../../store/services/rgb_ring.py):

| Field     | Type   | Meaning                                             |
| --------- | ------ | -------------------------------------------------- |
| `is_busy` | `bool` | Whether the ring is mid-animation (set via `RgbRingSetIsBusyAction`). |
| `brightness_mode` | `RgbRingBrightnessMode` | `default`, `auto` or `manual`. Persisted as `rgb_ring:brightness_mode`. |
| `manual_brightness` | `float` | The Manual level, 0.1–1.0 in 0.1 steps. Persisted as `rgb_ring:manual_brightness`. |
| `ambient_lux` | `float \| None` | The last light reading taken while the ring was dark; Auto uses it. `None` until one arrives or with no working sensor. Not persisted. |
| `is_lit` | `bool \| None` | Whether any pixel is lit, as the LED daemon streams it. `None` until the stream reports, or while it is down. Not persisted. |

## Actions & Events

Per the store contract, **the event is emitted only from the reducer**; `setup.py` subscribes and
performs the privileged side effect. Every concrete command action subclasses `RgbRingCommandAction`
and implements `as_command()`:

| Action                          | Reducer result                                                      |
| ------------------------------- | ------------------------------------------------------------------- |
| `RgbRingSetIsBusyAction`        | Updates `is_busy` (no event).                                       |
| `RgbRingSetBrightnessModeAction` | Sets `brightness_mode` (no event).                                 |
| `RgbRingSetAmbientLuxAction` | Sets `ambient_lux` (no event).                                         |
| `RgbRingSetIsLitAction` | Sets `is_lit` (no event).                                                   |
| `RgbRingChangeManualBrightnessAction` | Steps `manual_brightness` by `amount`, clamped to 0.1–1.0, and sets the mode to Manual (no event). |
| `RgbRingCommandAction` (any subclass) | Builds `action.as_command()`; if non-empty → `RgbRingCommandEvent(command=<split words>)`. |

Command action families (see `store/services/rgb_ring.py`): `RgbRingSetEnabledAction`,
`RgbRingSetAllAction`, `RgbRingSetBrightnessAction`, `RgbRingBlankAction`, `RgbRingRainbowAction`,
`RgbRingPulseAction`, `RgbRingBlinkAction`, `RgbRingSpinningWheelAction`,
`RgbRingProgressWheelAction` / `…StepAction`, `RgbRingFillUptoAction`, `RgbRingFillDownfromAction`,
and `RgbRingSequenceAction` (joins sub-commands with `|`). Mixins `RgbRingWaitableCommandAction`
(adds `wait`) and `RgbRingColorfulCommandAction` (adds RGB(W) `color`) compose the argument strings.

`RgbRingCommandEvent(command: list[str])` is the single event; its handler runs `send_command('led',
*command)`.

## Runtime & Setup

`init_service()` (`setup.py:8`) is **hardware-gated by EEPROM** — it does nothing unless the device
advertises a NeoPixel LED:

```python
eeprom_data = get_eeprom_data()
if (led := eeprom_data.get('led')) is None or led.get('model') != 'neopixel':
    return

async def handle_rgb_ring_command(event: RgbRingCommandEvent) -> None:
    await send_command('led', *event.command)

store.subscribe_event(RgbRingCommandEvent, handle_rgb_ring_command)
store.dispatch(RgbRingPulseAction(repetitions=2, wait=180))
```

- **Event subscription:** `RgbRingCommandEvent → handle_rgb_ring_command`, which is the only place
  the LED daemon is invoked.
- **Boot feedback:** dispatches a two-repetition pulse so the ring signals a successful start.
- **Brightness:** an autorun whose selector is `to_pwm(effective_brightness(...))` itself dispatches
  `RgbRingSetBrightnessAction` only when the level changes; its first run re-applies the persisted
  level at boot, since the daemon forgets it. Time comes from `state.localization.clock`.
- **Ambient light:** the ring sits next to the light sensor, so trusting every reading would loop:
  a lit ring raises the reading, which brightens the ring. `ambient.py` is event-driven, with no
  polling. It holds one `led watch` stream open and mirrors each `lit`/`dark` line into `is_lit`,
  reconnecting after 5 s if the system manager restarts (with `is_lit = None` meanwhile).
  Going dark starts a single 2 s timer and going lit cancels it. Once it fires, the current
  reading and every new one the sensors service publishes are copied into `ambient_lux`, until
  the ring lights again. The sensor is read once a second and integrates ~50 ms, so a reading
  accepted after 2 s of darkness can't include the ring's light. While the ring is lit, the last
  trusted reading is kept. The reading comes only from a built-in, `ACTIVE` sensor device
  with an `illuminance` entity, because the legacy `state.sensors.light` slot reports 0.0 when the
  sensor is absent, which would read as a dark room.
- Returns its subscriptions (event handler, autoruns, path matcher) so a service restart tears them
  down; on non-NeoPixel hardware it returns `[]` and registers nothing.

## User Interface

Settings → Hardware → LED Ring (priority 30):

- **Brightness: <mode>** → a selection menu of Default / Auto / Manual.
- **Adjust brightness** → a generic `status` render page (`stream_id='rgb_ring:brightness'`). Up/Down
  on a render view arrive as `ApplicationScrollEvent`; while this page is on top they step the
  manual level by 10%, which switches to Manual. The page text updates and the whole ring lights
  white at the new level as a preview; closing the page restores the effective level and blanks
  the ring.

The ring is otherwise a physical output driven by actions from other services.

## System / Hardware Integration

- **EEPROM gate:** `get_eeprom_data()['led']['model'] == 'neopixel'` decides whether the service
  activates at all.
- **Privileged LED daemon:** all ring effects run root-side via `send_command('led', …)`; the
  service never touches GPIO/SPI directly. The command grammar is exactly the string produced by each
  action's `as_command()`.
- **Brightness in the daemon** (`system/system_manager/led.py`): a lone `set_brightness <v>` command
  is applied without stopping the running animation; the next animation picks it up.
  Every `show()` checks whether any pixel is lit; when that flips, `led watch` streams `lit` or
  `dark` to its clients, starting with the current state. A flip counter means a watcher that
  wakes late still reports a flash that came and went (as `lit`, `dark`).
  `adjust_brightness` rounds each channel and keeps a lit one at 1 or above, so at the lowest
  levels a dim channel doesn't drop to 0 (orange turning red, a pixel going dark). Every other
  command still stops the running one first. Static states (`set_all`, `progress_wheel`) are not
  re-rendered when the level changes.

## Cross-Service Interactions

The ring is a shared output; many services dispatch its actions (they never read its slice):

- `090-assistant` — listening/thinking feedback (e.g. `RgbRingBlinkAction`).
- `090-speech-recognition` — voice command bindings map keys like `rgb:red` to `RgbRingSetAllAction`
  (`commands.py`, `setup.py`).
- `010-notifications` — notification feedback.
- `090-infrared` — remote-triggered effects.

## Configuration

No env vars or secrets. Behavior hinges on the EEPROM `led` entry; per-action defaults (e.g. pulse
`repetitions=5`, `wait=100`, default color `(255,255,255)`) live in `store/services/rgb_ring.py`.

## Testing & Development Notes

Related tests:

| Test                                          | Tier        | What it covers                                                     |
| --------------------------------------------- | ----------- | ---------------------------------------------------------------- |
| `tests/integration/test_services.py`          | Integration | Asserts the `rgb_ring` service registers and the store snapshot matches. |
| `tests/store/test_rgb_ring_brightness.py`     | Unit        | Brightness modes, the Auto curve and night window, and the mode/manual-level reducer cases. |
| `tests/store/test_speech_recognition_commands.py` | Unit    | Indirectly: asserts `rgb:red` resolves to `RgbRingSetAllAction(color=red)`. |
| `tests/store/test_assistant_listening_metadata.py` | Unit   | Indirectly: asserts the assistant emits `RgbRingBlinkAction` during listening. |

> There is **no dedicated unit test** for the RGB Ring reducer or the `as_command()` builders — and
> those builders are the highest-value thing to cover, since they are pure string generators with
> tricky mixin composition and validation (e.g. `RgbRingSetBrightnessAction` raises for out-of-range
> values). Adding `tests/store/test_rgb_ring_reducer.py` asserting `as_command()` output per action
> (and that `RgbRingCommandAction` → `RgbRingCommandEvent(command=[...])`) is a strong first
> contribution.

**Maintenance when you change this service:**

- **New command action / changed `as_command()` grammar** → add/extend a pure unit test asserting the
  exact command string; the reducer just splits and wraps it in `RgbRingCommandEvent`.
- **`RgbRingState` shape** → regenerate store snapshots (never hand-edit); `test_services.py` picks
  it up.
- **Runtime is hardware/EEPROM-gated:** on a dev host (no NeoPixel EEPROM) `init_service()` returns
  early and `send_command('led', …)` is unavailable, so verify actual ring behavior on-device.

To exercise manually: on-device, trigger a listening/notification flow (or dispatch a
`RgbRingPulseAction`) and confirm the LED ring animates and the boot pulse fires at startup.
