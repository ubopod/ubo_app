"""Tests for how sequenced audio is sent to MCU ("tcp-lite") clients."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING

import pytest
from ubo_bindings.store.v1 import SubscribeEventRequest, SubscribeEventResponse
from ubo_bindings.ubo.v1 import (
    AudioPlayAudioSequenceEvent,
    AudioSample,
    AudioSequenceSource,
    AudioStopPlaybackEvent,
    Event,
)

from ubo_app.rpc import mcu_audio, mcu_server
from ubo_app.rpc.mcu_audio import MAX_CHUNK_BYTES, McuAudioSender

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

FULL_FRAME_BYTES = 48_512  # one resampled 0.5 s TTS frame
SMALL_CHUNK_BYTES = 960  # 10 ms, so tests that check order run quickly


def _event(
    index: int,
    *,
    size: int = SMALL_CHUNK_BYTES,
    sequence_id: str = 'a',
    is_end: bool = False,
    source: AudioSequenceSource = AudioSequenceSource.OTHER,
) -> AudioPlayAudioSequenceEvent:
    """Build an event whose audio bytes all equal its index."""
    return AudioPlayAudioSequenceEvent(
        volume=0.5,
        id=sequence_id,
        index=index,
        source=source,
        sample=None
        if is_end
        else AudioSample(
            data=bytes([index]) * size,
            channels=1,
            rate=48_000,
            width=2,
        ),
    )


class _Device:
    """Record what is sent to the device, and when."""

    def __init__(self) -> None:
        self.received: list[AudioPlayAudioSequenceEvent] = []
        self.times: list[float] = []
        self.sender = McuAudioSender(self._receive)

    async def _receive(self, event: AudioPlayAudioSequenceEvent) -> None:
        self.received.append(event)
        self.times.append(time.monotonic())

    @property
    def played(self) -> list[tuple[str, int]]:
        """The (sequence id, original index) of each audio chunk sent."""
        return [(e.id, e.sample.data[0]) for e in self.received if e.sample]

    async def wait_for(self, count: int) -> None:
        async with asyncio.timeout(5):
            while len(self.received) < count:  # noqa: ASYNC110
                await asyncio.sleep(0.005)


@pytest.fixture
async def device() -> AsyncIterator[_Device]:
    """Run a sender for the duration of a test."""
    device = _Device()
    task = asyncio.create_task(device.sender.run())
    yield device
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def test_full_frame_is_split_without_losing_or_changing_audio(
    device: _Device,
) -> None:
    """Pieces fit the device, keep whole samples and are numbered in order."""
    frames = [
        _event(index, size=FULL_FRAME_BYTES, source=AudioSequenceSource.ASSISTANT_LIVE)
        for index in range(2)
    ]
    for frame in frames:
        device.sender.add(frame)
    await device.wait_for(12)

    samples = [event.sample for event in device.received]
    assert all(sample is not None for sample in samples)
    data = [sample.data for sample in samples if sample]
    assert all(len(piece) <= MAX_CHUNK_BYTES for piece in data)
    assert all(len(piece) % 2 == 0 for piece in data)
    assert b''.join(data) == b''.join(f.sample.data for f in frames if f.sample)
    assert [event.index for event in device.received] == list(range(12))
    first = device.received[0]
    assert (first.id, first.volume, first.source) == (
        'a',
        0.5,
        AudioSequenceSource.ASSISTANT_LIVE,
    )
    assert first.sample
    assert (first.sample.channels, first.sample.rate, first.sample.width) == (
        1,
        48_000,
        2,
    )


async def test_chunks_are_sent_in_index_order(device: _Device) -> None:
    """The device plays in arrival order, so order must be fixed before sending."""
    for index in (2, 0, 1, 4, 3):
        device.sender.add(_event(index))
    await device.wait_for(5)

    assert device.played == [('a', index) for index in range(5)]


async def test_late_chunk_within_the_grace_period_is_not_skipped(
    device: _Device,
) -> None:
    """A chunk that overtakes another waits for it."""
    device.sender.add(_event(1))
    await asyncio.sleep(0.15)
    assert device.received == []
    device.sender.add(_event(0))
    await device.wait_for(2)

    assert device.played == [('a', 0), ('a', 1)]


async def test_missing_chunk_is_skipped_and_stays_skipped(device: _Device) -> None:
    """A lost chunk costs a short wait, and is dropped if it turns up afterwards."""
    device.sender.add(_event(0))
    device.sender.add(_event(2))
    await device.wait_for(2)
    device.sender.add(_event(1))
    device.sender.add(_event(3))
    await device.wait_for(3)

    assert device.played == [('a', 0), ('a', 2), ('a', 3)]


async def test_sequence_resumed_midway_is_sent(device: _Device) -> None:
    """After a stop, the rest of a sequence has no chunk 0 and must still play."""
    device.sender.add(_event(57))
    device.sender.add(_event(56))
    await device.wait_for(2)

    assert device.played == [('a', 56), ('a', 57)]


async def test_audio_is_sent_just_ahead_of_playback(
    device: _Device,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audio core receives at once must not be sent at once."""
    monkeypatch.setattr(mcu_audio, 'LEAD_SECONDS', 0.2)
    for index in range(2):
        device.sender.add(_event(index, size=FULL_FRAME_BYTES))
    await device.wait_for(12)

    start = device.times[0]
    sent_seconds = 0.0
    for event, sent_at in zip(device.received, device.times, strict=True):
        assert sent_seconds - (sent_at - start) <= 0.2 + 0.02
        assert event.sample
        sent_seconds += len(event.sample.data) / 96_000


async def test_clear_drops_unsent_audio_and_lets_new_audio_start_at_once(
    device: _Device,
) -> None:
    """Stopping must not leave the rest of a frame, or its delay, behind."""
    for index in range(4):
        device.sender.add(_event(index, size=FULL_FRAME_BYTES))
    await device.wait_for(3)
    device.sender.clear()
    sent = len(device.received)
    await asyncio.sleep(0.3)
    assert len(device.received) == sent

    device.sender.add(_event(9, sequence_id='b', size=SMALL_CHUNK_BYTES))
    device.sender.add(_event(0, sequence_id='b', size=SMALL_CHUNK_BYTES))
    added_at = time.monotonic()
    await device.wait_for(sent + 1)

    assert device.played[sent] == ('b', 0)
    assert device.times[sent] - added_at < 0.15


async def test_new_live_answer_replaces_the_old_one(device: _Device) -> None:
    """A new live sequence means the old answer was interrupted."""
    live = AudioSequenceSource.ASSISTANT_LIVE
    for index in range(6):
        device.sender.add(_event(index, size=FULL_FRAME_BYTES, source=live))
    await device.wait_for(2)
    device.sender.add(_event(0, sequence_id='b', source=live))
    sent = len(device.received)
    await device.wait_for(sent + 1)

    assert device.played[sent:] == [('b', 0)]


async def test_other_sequences_are_queued_not_replaced(device: _Device) -> None:
    """Only live answers replace each other."""
    for index in range(2):
        device.sender.add(_event(index))
    device.sender.add(_event(0, sequence_id='b'))
    await device.wait_for(3)

    assert device.played == [('a', 0), ('a', 1), ('b', 0)]


async def test_end_marker_is_sent_last_and_forgets_the_sequence(
    device: _Device,
) -> None:
    """The end marker must not overtake audio or leave state behind."""
    device.sender.add(_event(2, is_end=True))
    device.sender.add(_event(1))
    device.sender.add(_event(0))
    await device.wait_for(3)
    await asyncio.sleep(0)

    assert [event.sample is None for event in device.received] == [False, False, True]
    assert [event.index for event in device.received] == [0, 1, 2]
    assert device.sender.sequence_count == 0


async def test_pending_audio_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """A device that stops reading must not use up core's memory."""
    monkeypatch.setattr(mcu_audio, 'MAX_PENDING_CHUNKS', 3)
    device = _Device()  # nothing is draining it
    for index in range(10):
        device.sender.add(_event(index))

    assert device.sender.pending_count == 3


async def test_end_marker_is_not_dropped_when_pending_queue_is_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Backpressure may drop audio chunks but must still accept the end sentinel."""
    monkeypatch.setattr(mcu_audio, 'MAX_PENDING_CHUNKS', 2)
    device = _Device()
    device.sender.add(_event(0))
    device.sender.add(_event(1))
    device.sender.add(_event(2))  # dropped
    device.sender.add(_event(3, is_end=True))  # must be kept

    task = asyncio.create_task(device.sender.run())
    try:
        await device.wait_for(3)
        await asyncio.sleep(0)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert device.received[-1].sample is None
    assert device.sender.sequence_count == 0


async def test_clear_interrupts_active_pacing_sleep(
    device: _Device,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``clear()`` must wake a long pacing sleep immediately for new audio."""
    monkeypatch.setattr(mcu_audio, 'LEAD_SECONDS', 0.05)
    # 8 kHz mono 16-bit: one 8 KB piece is ~0.51 s, pushing run() into a long sleep.
    slow_sample = AudioSample(
        data=b'\x00' * (MAX_CHUNK_BYTES * 2),
        channels=1,
        rate=8_000,
        width=2,
    )
    device.sender.add(
        AudioPlayAudioSequenceEvent(
            id='slow',
            index=0,
            sample=slow_sample,
            volume=1.0,
            source=AudioSequenceSource.OTHER,
        ),
    )
    await device.wait_for(1)
    # Wait briefly so run() enters the ~0.46 s pacing sleep before piece 2.
    await asyncio.sleep(0.02)

    started = time.monotonic()
    device.sender.clear()
    device.sender.add(_event(0, sequence_id='urgent'))
    await device.wait_for(2)

    assert device.played[1] == ('urgent', 0)
    assert time.monotonic() - started < 0.2


async def test_malformed_zero_rate_sample_does_not_crash_sender(
    device: _Device,
) -> None:
    """A zero-rate/zero-channel sample must be ignored, not crash the task."""
    bad_sample = AudioSample(data=b'\x01\x02', channels=0, rate=0, width=0)
    device.sender.add(
        AudioPlayAudioSequenceEvent(
            id='bad',
            index=0,
            sample=bad_sample,
            volume=1.0,
            source=AudioSequenceSource.OTHER,
        ),
    )
    device.sender.add(_event(0, sequence_id='good'))
    await device.wait_for(1)

    assert device.played == [('good', 0)]


async def test_stale_incomplete_non_live_sequences_are_evicted(
    device: _Device,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Drained non-live sequences missing end markers must not grow unboundedly."""
    monkeypatch.setattr(mcu_audio, 'MAX_TRACKED_SEQUENCES', 3)
    for i in range(6):
        device.sender.add(_event(0, sequence_id=f's{i}'))
        await device.wait_for(i + 1)

    assert device.sender.sequence_count <= 3


class _Writer:
    """Collect the messages the server writes to the socket."""

    def __init__(self) -> None:
        self.messages: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.messages.append(data)

    async def drain(self) -> None:
        await asyncio.sleep(0)


@pytest.mark.parametrize(
    'event',
    [
        _event(0, size=0),
        _event(3, size=100, source=AudioSequenceSource.ASSISTANT_LIVE),
        _event(200, size=MAX_CHUNK_BYTES, sequence_id='a' * 50),
        _event(7, is_end=True),
    ],
    ids=['empty', 'small', 'full', 'end'],
)
def test_audio_is_encoded_exactly_as_the_real_message(
    event: AudioPlayAudioSequenceEvent,
) -> None:
    """The faster encoding must not change what the device receives."""
    response = SubscribeEventResponse(
        event=Event(audio_play_audio_sequence_event=event),
    )

    assert mcu_server._encode_audio_response(event) == bytes(response)  # noqa: SLF001


async def test_stop_overtakes_queued_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the real server code: a stop isn't stuck behind a long answer."""

    class FakeStoreService:
        async def subscribe_event(
            self,
            _request: SubscribeEventRequest,
        ) -> AsyncIterator[SubscribeEventResponse]:
            for index in range(20):  # 10 s of audio, all at once
                yield SubscribeEventResponse(
                    event=Event(
                        audio_play_audio_sequence_event=_event(
                            index,
                            size=FULL_FRAME_BYTES,
                        ),
                    ),
                )
            await asyncio.sleep(0.2)
            yield SubscribeEventResponse(
                event=Event(audio_stop_playback_event=AudioStopPlaybackEvent()),
            )
            await asyncio.sleep(0.3)

    monkeypatch.setattr(mcu_server, 'StoreService', FakeStoreService)
    writer = _Writer()
    async with asyncio.timeout(5):
        await mcu_server._serve_subscribe_event(  # noqa: SLF001
            SubscribeEventRequest().SerializeToString(),
            writer,  # pyright: ignore [reportArgumentType]
        )

    assert all(len(message) < MAX_CHUNK_BYTES + 256 for message in writer.messages)
    # About 0.5 s of lead plus 0.2 s of playback: far less than the 10 s queued.
    assert 1 < len(writer.messages) < 15
    reader = asyncio.StreamReader()
    reader.feed_data(writer.messages[-1])
    _, payload = await mcu_server._read_frame(reader)  # noqa: SLF001
    last = SubscribeEventResponse().parse(payload).event
    assert last.audio_stop_playback_event == AudioStopPlaybackEvent()


async def test_write_error_ends_the_subscription(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed audio write must close the connection, as other writes do."""

    class FakeStoreService:
        async def subscribe_event(
            self,
            _request: SubscribeEventRequest,
        ) -> AsyncIterator[SubscribeEventResponse]:
            for index in range(100):
                yield SubscribeEventResponse(
                    event=Event(audio_play_audio_sequence_event=_event(index)),
                )
                await asyncio.sleep(0.01)

    class BrokenWriter(_Writer):
        async def drain(self) -> None:
            raise ConnectionResetError

    monkeypatch.setattr(mcu_server, 'StoreService', FakeStoreService)
    with pytest.raises(ConnectionResetError):
        await mcu_server._serve_subscribe_event(  # noqa: SLF001
            SubscribeEventRequest().SerializeToString(),
            BrokenWriter(),  # pyright: ignore [reportArgumentType]
        )


async def test_write_error_ends_idle_subscription(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed audio write must end an idle subscription immediately."""
    closed = asyncio.Event()

    class IdleStoreService:
        async def subscribe_event(
            self,
            _request: SubscribeEventRequest,
        ) -> AsyncIterator[SubscribeEventResponse]:
            try:
                yield SubscribeEventResponse(
                    event=Event(audio_play_audio_sequence_event=_event(0)),
                )
                await asyncio.Event().wait()
            finally:
                closed.set()

    class BrokenWriter(_Writer):
        async def drain(self) -> None:
            raise ConnectionResetError

    monkeypatch.setattr(mcu_server, 'StoreService', IdleStoreService)
    async with asyncio.timeout(2):
        with pytest.raises(ConnectionResetError):
            await mcu_server._serve_subscribe_event(  # noqa: SLF001
                SubscribeEventRequest().SerializeToString(),
                BrokenWriter(),  # pyright: ignore [reportArgumentType]
            )
    assert closed.is_set()
