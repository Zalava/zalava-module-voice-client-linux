"""In-memory audio orchestration for the laptop voice client.

All methods must be called on the same event-loop thread. Audio devices and
the network are injected so a device implementation cannot bypass the state
machine's capture/playback transitions.
"""

from collections import deque
from dataclasses import dataclass
from io import BytesIO
import wave

from voice_state import State, VoiceState


SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2
FRAME_SAMPLES = 2560  # common multiple of 1280 (wake word) and 512 (VAD)
FRAME_BYTES = FRAME_SAMPLES * SAMPLE_WIDTH


@dataclass(frozen=True)
class CapturedTurn:
    generation: int
    audio_wav: bytes


class AudioLoop:
    """Single-threaded audio lifecycle; audio is held only in bounded memory.

    ``capture`` supplies open()/close(), ``player`` supplies start(bytes)/stop(),
    and the detectors supply reset() and speech(frame)/wake(frame). Callers must
    poll the input device only while ``capture`` is open and pass 16 kHz PCM.
    Upload is the caller's responsibility and may begin only with CapturedTurn.
    """

    def __init__(self, capture, player, wake, vad, *, silence_frames=5, min_speech_frames=1, state=None):
        if silence_frames < 1:
            raise ValueError("silence_frames must be positive")
        if min_speech_frames < 1:
            raise ValueError("min_speech_frames must be positive")
        self.capture = capture
        self.player = player
        self.wake_detector = wake
        self.vad = vad
        self.silence_frames = silence_frames
        self.min_speech_frames = min_speech_frames
        self.state = state or VoiceState()
        self._capture_open = False
        self._frames = []
        self._pre_roll = deque(maxlen=2)
        self._silence = 0
        self._speech_frames = 0

    def connect(self):
        self.state.reconnect()
        self._sync_capture()

    def enable(self):
        self.state.enable()
        self._sync_capture()

    def disable(self):
        self.state.disable()
        self._reset()
        self.player.stop()
        self._sync_capture()

    def mute(self):
        self.state.mute()
        self._reset()
        self.player.stop()
        self._sync_capture()

    def unmute(self):
        self.state.unmute()
        self._sync_capture()

    def disconnect(self):
        self.state.disconnect()
        self._reset()
        self.player.stop()
        self._sync_capture()

    def tick(self, now):
        if self.state.expire(now):
            self._reset()
            self._sync_capture()

    def frame(self, pcm, now):
        if not self._capture_open or not self.state.capturing:
            return None
        if len(pcm) != FRAME_BYTES:
            raise ValueError("expected one 160 ms mono 16-bit PCM frame")
        self.tick(now)
        current = self.state.state
        generation = self.state.generation
        if current is State.WAITING:
            if self.wake_detector.wake(pcm):
                self.state.wake(generation, now, now)
                self._reset()
            return None
        if current not in (State.LISTENING, State.FOLLOW_UP):
            return None
        speech = self.vad.speech(pcm)
        if not self.state.speech_started:
            self._pre_roll.append(bytes(pcm))
            if not speech or not self.state.speech_start(generation, now):
                return None
            self._frames = list(self._pre_roll)
            self._pre_roll.clear()
            self._silence = 0
            self._speech_frames = 1
            return None
        self._frames.append(bytes(pcm))
        # Also bound memory if a broken clock or capture device supplies frames
        # faster than real time. Never upload a truncated utterance.
        max_frames = int(self.state.limits.utterance_seconds * SAMPLE_RATE / FRAME_SAMPLES) + 3
        if len(self._frames) > max_frames:
            self.state.disconnect()
            self._reset()
            self._sync_capture()
            return None
        if speech:
            self._speech_frames += 1
            self._silence = 0
        else:
            self._silence += 1
        if self._silence < self.silence_frames:
            return None
        if self._speech_frames < self.min_speech_frames:
            self.state.abort_utterance()
            self._reset()
            self._sync_capture()
            return None
        generation = self.state.speech_end(self.state.generation, now)
        if generation is None:
            self._reset()
            return None
        # Stop and close the microphone before handing any audio to the network.
        self._sync_capture()
        audio = self._wav()
        self._reset()
        return CapturedTurn(generation, audio)

    def reply(self, generation, audio):
        """Start a complete received reply only for the still-current turn."""
        if not audio or self.state.play(generation) is None:
            return None
        self._sync_capture()
        try:
            self.player.start(audio)
        except Exception:
            self.disconnect()
            raise
        return self.state.generation

    def silence(self, generation):
        if self.state.silence(generation) is not None:
            self._reset()
            self._sync_capture()

    def playback_finished(self, generation, now):
        if self.state.playback_finished(generation, now) is None:
            return
        self._reset()
        self._sync_capture()

    def recover_overflow(self):
        self._capture_open = False
        self.state.abort_utterance()
        self._reset()
        self._sync_capture()

    def _wav(self):
        output = BytesIO()
        with wave.open(output, "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(SAMPLE_WIDTH)
            writer.setframerate(SAMPLE_RATE)
            writer.writeframes(b"".join(self._frames))
        return output.getvalue()

    def _reset(self):
        self._frames.clear()
        self._pre_roll.clear()
        self._silence = 0
        self._speech_frames = 0
        self.wake_detector.reset()
        self.vad.reset()

    def _sync_capture(self):
        should_open = self.state.capturing
        if should_open and not self._capture_open:
            self.capture.open()
            self._capture_open = True
        elif not should_open and self._capture_open:
            # Mark closed even if device cleanup fails; the caller must treat
            # that failure as fatal and never start playback.
            self._capture_open = False
            self.capture.close()
