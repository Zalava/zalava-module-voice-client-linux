"""Deterministic lifecycle for a local, half-duplex voice endpoint."""
from dataclasses import dataclass
from enum import Enum, auto
import math


class State(Enum):
    DISABLED = auto()
    MUTED = auto()
    DISCONNECTED = auto()
    WAITING = auto()
    LISTENING = auto()
    PROCESSING = auto()
    SPEAKING = auto()
    FOLLOW_UP = auto()


@dataclass(frozen=True)
class Limits:
    start_seconds: float = 5.0
    utterance_seconds: float = 20.0
    follow_up_seconds: float = 5.0
    wake_age_seconds: float = 0.5

    def __post_init__(self):
        values = (self.start_seconds, self.utterance_seconds,
                  self.follow_up_seconds, self.wake_age_seconds)
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise ValueError("all voice windows must be positive")


class VoiceState:
    """No microphone samples are stored; timestamps are monotonic seconds.

    Generation numbers invalidate asynchronous wake, network and playback callbacks
    after mute, disable, disconnect, or the end of a capture cycle.
    """

    def __init__(self, limits=Limits()):
        self.limits = limits
        self.state = State.DISABLED
        self.generation = 0
        self.deadline = None
        self.speech_started = False
        self.connected = False

    @property
    def capturing(self):
        return self.state in (State.WAITING, State.LISTENING, State.FOLLOW_UP)

    def _transition(self, state, deadline=None):
        self.generation += 1
        self.state = state
        self.deadline = deadline
        self.speech_started = False
        return self.generation

    def enable(self):
        if self.state is State.DISABLED:
            self._transition(State.WAITING if self.connected else State.DISCONNECTED)
        return self.generation

    def disable(self):
        self._transition(State.DISABLED)

    def mute(self):
        if self.state is not State.DISABLED:
            self._transition(State.MUTED)

    def unmute(self):
        if self.state is State.MUTED:
            self._transition(State.WAITING if self.connected else State.DISCONNECTED)
        return self.generation

    def disconnect(self):
        self.connected = False
        if self.state not in (State.DISABLED, State.MUTED):
            self._transition(State.DISCONNECTED)

    def reconnect(self):
        self.connected = True
        if self.state is State.DISCONNECTED:
            self._transition(State.WAITING)
        return self.generation

    def wake(self, generation, detected_at, now):
        if (generation != self.generation or self.state is not State.WAITING
                or detected_at > now or now - detected_at > self.limits.wake_age_seconds):
            return None
        return self._transition(State.LISTENING, now + self.limits.start_seconds)

    def speech_start(self, generation, now):
        if generation != self.generation:
            return False
        if self.state is State.FOLLOW_UP:
            if now >= self.deadline:
                self._transition(State.WAITING)
                return False
            self._transition(State.LISTENING, now + self.limits.utterance_seconds)
            self.speech_started = True
            return True
        if self.state is not State.LISTENING or now >= self.deadline:
            self.expire(now)
            return False
        if not self.speech_started:
            self.speech_started = True
            self.deadline = now + self.limits.utterance_seconds
        return True

    def speech_end(self, generation, now):
        if generation != self.generation:
            return None
        if (self.state is not State.LISTENING or not self.speech_started
                or now >= self.deadline):
            self.expire(now)
            return None
        return self._transition(State.PROCESSING)

    def play(self, generation):
        if generation != self.generation or self.state is not State.PROCESSING:
            return None
        return self._transition(State.SPEAKING)

    def silence(self, generation):
        if generation != self.generation or self.state is not State.PROCESSING:
            return None
        return self._transition(State.WAITING)

    def abort_utterance(self):
        if self.state in (State.LISTENING, State.FOLLOW_UP):
            self._transition(State.WAITING)

    def playback_finished(self, generation, now):
        if generation != self.generation or self.state is not State.SPEAKING:
            return None
        return self._transition(State.FOLLOW_UP, now + self.limits.follow_up_seconds)

    def expire(self, now):
        if self.deadline is not None and now >= self.deadline:
            self._transition(State.WAITING)
            return True
        return False
