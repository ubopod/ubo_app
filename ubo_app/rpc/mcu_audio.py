"""Sends sequenced audio to one MCU ("tcp-lite") client.

Core handles TTS in whole frames (~48 KB for 0.5 s): protobuf costs the same per
message whatever its size, so smaller chunks made playback on the device itself
choppy. Microcontrollers can't handle them like that, for three reasons:

- The ESP32-C6 has a 16 KB playback buffer and little free memory, so each frame
  is split into pieces of up to ``MAX_CHUNK_BYTES``.
- They play audio in the order it arrives, and frames can reach core out of
  order, so they are put back in order first.
- A whole answer can reach core within a few seconds. Sent at once, it would sit
  in the socket buffer (up to 4 MB, over 40 s of audio) and hold up everything
  behind it, such as a stop or a menu update. So it is sent just ahead of
  playback, and other events don't wait for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ubo_app.logger import logger

from ubo_bindings.ubo.v1 import (
    AudioPlayAudioSequenceEvent,
    AudioSample,
    AudioSequenceSource,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

# ~85 ms at 48 kHz. Two fit in the ESP32-C6's playback buffer.
MAX_CHUNK_BYTES = 8192
# How far ahead of playback audio is sent, to absorb network delays. This is also
# roughly how long other events can be held up by audio already sent.
LEAD_SECONDS = 0.5
# How long to wait for a missing chunk before skipping it. Matches
# ``SEQUENCE_START_GRACE_SECONDS`` in the audio service.
MISSING_CHUNK_GRACE_SECONDS = 0.3
# Frames held for a client that can't keep up: about two minutes of TTS.
MAX_PENDING_CHUNKS = 256
# Cap tracked sequences so incomplete non-live streams (missing end sentinels)
# cannot grow ``_sequences`` without bound.
MAX_TRACKED_SEQUENCES = 64


@dataclass(eq=False)
class _Sequence:
    source: AudioSequenceSource | None
    pending: dict[int, AudioPlayAudioSequenceEvent] = field(default_factory=dict)
    # Index of the next chunk to send.
    head: int = 0
    # Number of pieces sent, which is also the next piece's index.
    sent: int = 0
    # When to stop waiting for ``head``, while later chunks are waiting for it.
    skip_at: float | None = None


def _split(sample: AudioSample) -> Iterator[AudioSample]:
    """Split a sample into pieces without cutting an audio frame in two."""
    if (
        not sample.data
        or sample.channels <= 0
        or sample.width <= 0
        or sample.rate <= 0
    ):
        return
    align = sample.channels * sample.width
    step = max(align, MAX_CHUNK_BYTES // align * align)
    for offset in range(0, len(sample.data), step):
        yield AudioSample(
            data=sample.data[offset : offset + step],
            channels=sample.channels,
            rate=sample.rate,
            width=sample.width,
        )


class McuAudioSender:
    """Orders, splits and paces the audio sent to one client."""

    def __init__(
        self,
        send: Callable[[AudioPlayAudioSequenceEvent], Awaitable[None]],
    ) -> None:
        """Initialize the sender with the function that writes to the client."""
        self._send = send
        self._sequences: dict[str, _Sequence] = {}
        self._changed = asyncio.Event()
        self._pace_interrupt = asyncio.Event()
        # When the client will have played everything sent so far.
        self._played_until = 0.0

    @property
    def pending_count(self) -> int:
        """Number of chunks that haven't started being sent."""
        return sum(len(sequence.pending) for sequence in self._sequences.values())

    @property
    def sequence_count(self) -> int:
        """Number of sequences being tracked."""
        return len(self._sequences)

    def add(self, event: AudioPlayAudioSequenceEvent) -> None:
        """Queue a chunk to be sent in its place in the sequence."""
        sequence = self._sequences.get(event.id)
        if sequence is None:
            if event.source == AudioSequenceSource.ASSISTANT_LIVE:
                # The live pipeline only starts a new sequence when the previous
                # answer was interrupted, so don't make the new one wait for it.
                before = len(self._sequences)
                self._sequences = {
                    id_: other
                    for id_, other in self._sequences.items()
                    if other.source != AudioSequenceSource.ASSISTANT_LIVE
                }
                if len(self._sequences) != before:
                    self._pace_interrupt.set()
            if len(self._sequences) >= MAX_TRACKED_SEQUENCES:
                for stale_id, stale in list(self._sequences.items()):
                    if not stale.pending:
                        del self._sequences[stale_id]
                        if len(self._sequences) < MAX_TRACKED_SEQUENCES:
                            break
            sequence = self._sequences[event.id] = _Sequence(source=event.source)

        if event.index < sequence.head:
            # Already skipped. Playing it now would be out of order.
            return
        if event.sample is not None and self.pending_count >= MAX_PENDING_CHUNKS:
            logger.warning(
                'MCU client is too slow, dropping an audio chunk',
                extra={'sequence_id': event.id, 'index': event.index},
            )
            return
        sequence.pending[event.index] = event
        self._changed.set()

    def clear(self) -> None:
        """Drop all unsent audio. The client drops what it already has."""
        self._sequences.clear()
        self._played_until = 0.0
        self._pace_interrupt.set()
        self._changed.set()

    async def run(self) -> None:
        """Send queued audio until cancelled."""
        while True:
            sequence, event = await self._next_chunk()
            if event.sample is None:
                # End of the sequence. Nothing follows it.
                del self._sequences[event.id]
                await self._send_piece(sequence, event, None)
                continue
            for piece in _split(event.sample):
                delay = self._played_until - LEAD_SECONDS - time.monotonic()
                if delay > 0:
                    self._pace_interrupt.clear()
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(delay):
                            await self._pace_interrupt.wait()
                # Playback may have been stopped, or a new answer started.
                if self._sequences.get(event.id) is not sequence:
                    break
                self._played_until = max(
                    self._played_until,
                    time.monotonic(),
                ) + len(piece.data) / (piece.rate * piece.channels * piece.width)
                await self._send_piece(sequence, event, piece)

    async def _send_piece(
        self,
        sequence: _Sequence,
        event: AudioPlayAudioSequenceEvent,
        sample: AudioSample | None,
    ) -> None:
        index = sequence.sent
        sequence.sent += 1
        await self._send(
            AudioPlayAudioSequenceEvent(
                volume=event.volume,
                sample=sample,
                id=event.id,
                index=index,
                source=event.source,
            ),
        )

    async def _next_chunk(self) -> tuple[_Sequence, AudioPlayAudioSequenceEvent]:
        """Wait for the next chunk of the oldest sequence that has any."""
        while True:
            self._changed.clear()
            sequence = next(
                (item for item in self._sequences.values() if item.pending),
                None,
            )
            if sequence is None:
                await self._changed.wait()
                continue

            if sequence.head not in sequence.pending:
                now = time.monotonic()
                if sequence.skip_at is None:
                    sequence.skip_at = now + MISSING_CHUNK_GRACE_SECONDS
                if now < sequence.skip_at:
                    try:
                        async with asyncio.timeout(sequence.skip_at - now):
                            await self._changed.wait()
                    except TimeoutError:
                        pass
                    continue
                sequence.head = min(sequence.pending)

            event = sequence.pending.pop(sequence.head)
            sequence.head += 1
            sequence.skip_at = None
            return sequence, event
