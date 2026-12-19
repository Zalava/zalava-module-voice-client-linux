from concurrent.futures import Future
import unittest

from audio_loop import AudioLoop, default_wake_cue
from capture import CaptureOverflowError
from client_loop import LaptopClientLoop
from test_audio_loop import Detector, Device, Player, frame
from voice_state import Limits, State, VoiceState


class Capture(Device):
    def __init__(self):
        super().__init__()
        self.frames = []

    def read(self):
        assert self.opened
        return self.frames.pop(0)


class PollingPlayer(Player):
    def __init__(self, device):
        super().__init__(device)
        self.finished = False

    def poll(self):
        return True if self.finished else None


class Executor:
    def submit(self, function, audio):
        self.future = Future()
        self.audio = audio
        return self.future

    def shutdown(self, **kwargs):
        pass


class Transport:
    def connect(self):
        pass

    def turn(self, audio):
        raise AssertionError("the fake executor controls the result")


class ClientLoopTest(unittest.TestCase):
    def setUp(self):
        self.capture = Capture()
        self.player = PollingPlayer(self.capture)
        self.detector = Detector()
        self.audio = AudioLoop(self.capture, self.player, self.detector, self.detector,
                               silence_frames=1)
        self.executor = Executor()
        self.client = LaptopClientLoop(self.audio, Transport(), executor=self.executor, clock=lambda: 1)

    def start_turn(self):
        self.capture.frames = [frame(1), frame(2), frame(0)]
        self.client.command("enable")
        self.client.command("connect")
        for _ in range(3):
            self.client.step()
        self.assertIs(self.audio.state.state, State.PROCESSING)
        self.assertFalse(self.capture.opened)

    def test_request_then_playback_never_opens_capture_until_finished(self):
        self.start_turn()
        self.executor.future.set_result(b"spoken answer")
        self.client.step()
        self.assertFalse(self.capture.opened)
        self.assertEqual(self.player.played, [b"spoken answer"])
        self.player.finished = True
        self.capture.frames = [frame(0)]
        self.client.step()
        self.assertIs(self.audio.state.state, State.FOLLOW_UP)
        self.assertTrue(self.capture.opened)

    def test_mute_discards_late_network_completion(self):
        self.start_turn()
        self.executor.future.set_running_or_notify_cancel()
        self.client.command("mute")
        self.client.step()
        self.executor.future.set_result(b"late")
        self.client.step()
        self.assertEqual(self.player.played, [])
        self.assertIs(self.audio.state.state, State.MUTED)
        self.assertFalse(self.capture.opened)

    def test_silence_returns_to_wake_listening_without_playback(self):
        self.start_turn()
        self.executor.future.set_result(None)
        self.capture.frames = [frame(0)]
        self.client.step()
        self.assertIs(self.audio.state.state, State.WAITING)
        self.assertTrue(self.capture.opened)

    def test_wake_cue_polls_through_settling_and_supports_mute_during_waking(self):
        now = [0.0]
        state = VoiceState(Limits(post_playback_seconds=0.45, post_wake_seconds=0.2))
        cue = default_wake_cue()
        audio = AudioLoop(self.capture, self.player, self.detector, self.detector,
                          silence_frames=1, wake_cue=cue, state=state)
        client = LaptopClientLoop(audio, Transport(), executor=self.executor, clock=lambda: now[0])
        self.capture.frames = [frame(1), frame(0)]
        client.command("enable")
        client.command("connect")
        client.step()
        self.assertIs(audio.state.state, State.WAKING)
        self.assertFalse(self.capture.opened)
        self.assertEqual(self.player.played, [cue])
        now[0] = 0.1
        self.player.finished = True
        client.step()
        self.assertIs(audio.state.state, State.SETTLING)
        self.assertFalse(self.capture.opened)
        now[0] = 0.35
        client.step()
        self.assertIs(audio.state.state, State.LISTENING)
        self.assertTrue(self.capture.opened)
        # Mute during WAKING cancels cleanly.
        state.expire(10.0)
        self.player.finished = False
        self.capture.frames = [frame(1)]
        now[0] = 10.0
        client.step()
        self.assertIs(audio.state.state, State.WAKING)
        client.command("mute")
        client.step()
        self.assertIs(audio.state.state, State.MUTED)
        self.assertFalse(self.capture.opened)
        self.assertEqual(self.player.played, [])

    def test_network_failure_disconnects_without_playback(self):
        self.start_turn()
        self.executor.future.set_exception(OSError("network failure"))
        self.client.step()
        self.assertIs(self.audio.state.state, State.DISCONNECTED)
        self.assertEqual(self.client.error, "OSError")
        self.assertEqual(self.player.played, [])

    def test_mute_during_blocking_read_discards_last_frame(self):
        self.capture.frames = [frame(1), frame(2), frame(0)]
        self.client.command("enable")
        self.client.command("connect")
        self.client.step()
        self.client.step()
        read = self.capture.read

        def mute_during_read():
            self.client.command("mute")
            return read()

        self.capture.read = mute_during_read
        self.client.step()
        self.assertFalse(self.capture.opened)
        self.assertIs(self.audio.state.state, State.MUTED)
        self.assertFalse(hasattr(self.executor, "future"))

    def test_denied_room_connection_never_opens_capture(self):
        class DeniedTransport:
            def connect(self):
                raise PermissionError("scope revoked")

        self.client.transport = DeniedTransport()
        self.client.command("enable")
        self.client.command("connect")
        self.client.step()
        self.assertIs(self.audio.state.state, State.DISCONNECTED)
        self.assertFalse(self.capture.opened)
        self.assertEqual(self.client.error, "PermissionError")

    def test_capture_overflow_recovers_without_disconnecting_room(self):
        self.capture.frames = [frame(1), frame(2)]
        self.client.command("enable")
        self.client.command("connect")
        self.client.step()
        self.client.step()

        def overflow():
            self.capture.close()
            raise CaptureOverflowError("overflow")

        self.capture.read = overflow
        self.client.step()
        self.assertIsNone(self.client.error)
        self.assertTrue(self.audio.state.connected)
        self.assertIs(self.audio.state.state, State.WAITING)
        self.assertTrue(self.capture.opened)

    def test_wake_cue_polls_through_settling_and_supports_mute_during_waking(self):
        now = [0.0]
        state = VoiceState(Limits(post_playback_seconds=0.45, post_wake_seconds=0.2))
        cue = default_wake_cue()
        audio = AudioLoop(self.capture, self.player, self.detector, self.detector,
                          silence_frames=1, wake_cue=cue, state=state)
        client = LaptopClientLoop(audio, Transport(), executor=self.executor, clock=lambda: now[0])
        self.capture.frames = [frame(1), frame(0)]
        client.command("enable")
        client.command("connect")
        client.step()
        self.assertIs(audio.state.state, State.WAKING)
        self.assertFalse(self.capture.opened)
        self.assertEqual(self.player.played, [cue])
        now[0] = 0.1
        self.player.finished = True
        client.step()
        self.assertIs(audio.state.state, State.SETTLING)
        self.assertFalse(self.capture.opened)
        now[0] = 0.35
        client.step()
        self.assertIs(audio.state.state, State.LISTENING)
        self.assertTrue(self.capture.opened)
        # Mute during WAKING cancels cleanly.
        state.expire(10.0)
        self.player.finished = False
        self.capture.frames = [frame(1)]
        now[0] = 10.0
        client.step()
        self.assertIs(audio.state.state, State.WAKING)
        client.command("mute")
        client.step()
        self.assertIs(audio.state.state, State.MUTED)
        self.assertFalse(self.capture.opened)


if __name__ == "__main__":
    unittest.main()
