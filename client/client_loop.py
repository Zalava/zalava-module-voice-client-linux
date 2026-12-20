"""Single-owner event loop connecting capture, transport, and playback."""

from concurrent.futures import ThreadPoolExecutor
from queue import Empty, SimpleQueue
from time import monotonic

from capture import CaptureOverflowError
from voice_state import State


class LaptopClientLoop:
    """Use a dedicated room-scoped transport; never a personal web session.

    The transport's ``connect`` method verifies room authority and ``turn``
    accepts bounded WAV bytes and returns the encoded spoken reply. Both must
    enforce their own network timeouts. All audio
    state transitions occur on the caller's thread; the network worker only
    returns bytes and can never open a microphone or player.
    """

    def __init__(self, audio, transport, *, executor=None, clock=monotonic, enabled=lambda: True):
        self.enabled = enabled
        self.audio = audio
        self.transport = transport
        self.executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice")
        self.clock = clock
        self.commands = SimpleQueue()
        self._future = None
        self._turn_generation = None
        self.error = None

    def command(self, name):
        if name not in {"enable", "disable", "mute", "unmute", "connect", "disconnect"}:
            raise ValueError("unknown voice command")
        self.commands.put(name)

    def step(self):
        """Process commands, completions and at most one microphone frame."""
        try:
            self._commands()
            self._completed_turn()
            self._completed_playback()
            self.audio.tick(self.clock())
            if self.audio.state.capturing:
                generation = self.audio.state.generation
                frame = self.audio.capture.read()
                self._commands()
                if not self.enabled():
                    self.audio.disconnect()
                    return
                if self.audio.state.generation != generation:
                    return
                turn = self.audio.frame(frame, self.clock())
                if turn is not None:
                    if self._future is not None:
                        raise RuntimeError("previous turn is still finishing")
                    self._turn_generation = turn.generation
                    if not self.enabled():
                        self.audio.disconnect()
                        return
                    self._future = self.executor.submit(self.transport.turn, turn.audio_wav)
        except CaptureOverflowError:
            if self.enabled() and self.audio.state.connected:
                self.audio.recover_overflow()
            else:
                self.audio.disconnect()
        except Exception as error:
            self.error = type(error).__name__
            self.audio.disconnect()

    def close(self):
        self.audio.disable()
        if self._future is not None:
            self._future.cancel()
        if hasattr(self.transport, "close"):
            self.transport.close()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def _commands(self):
        while True:
            try:
                command = self.commands.get_nowait()
            except Empty:
                return
            if command == "connect":
                self.transport.connect()
            getattr(self.audio, command)()
            if command in {"disable", "mute", "disconnect"} and self._future is not None:
                self._future.cancel()

    def _completed_turn(self):
        if self._future is None or not self._future.done():
            return
        future, self._future = self._future, None
        generation, self._turn_generation = self._turn_generation, None
        # A stale completion is discarded, including any network error it carries.
        if generation != self.audio.state.generation or self.audio.state.state is not State.PROCESSING:
            return
        reply = future.result()
        if reply is None:
            if not self.enabled():
                self.audio.disconnect()
                return
            self.audio.silence(generation)
            return
        if not reply:
            raise RuntimeError("empty speech reply")
        if not self.enabled():
            self.audio.disconnect()
            return
        self.audio.reply(generation, reply)

    def _completed_playback(self):
        state = self.audio.state.state
        if state not in (State.SPEAKING, State.WAKING):
            return
        if self.audio.player.poll() is True:
            if state is State.WAKING:
                self.audio.wake_cue_finished(self.audio.state.generation, self.clock())
            else:
                self.audio.playback_finished(self.audio.state.generation, self.clock())
