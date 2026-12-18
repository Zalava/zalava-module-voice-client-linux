import io
import unittest
import wave

from audio_loop import AudioLoop, FRAME_BYTES
from voice_state import Limits, State, VoiceState


class Device:
    def __init__(self):
        self.opened = False
        self.events = []

    def open(self):
        assert not self.opened
        self.opened = True
        self.events.append("open")

    def close(self):
        assert self.opened
        self.opened = False
        self.events.append("close")


class Player:
    def __init__(self, device):
        self.device = device
        self.played = []

    def start(self, audio):
        assert not self.device.opened
        self.played.append(audio)

    def stop(self):
        pass


class Detector:
    def wake(self, frame):
        return frame[0] == 1

    def speech(self, frame):
        return frame[0] == 2

    def reset(self):
        pass


def frame(first):
    return bytes([first]) + bytes(FRAME_BYTES - 1)


class AudioLoopTest(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.player = Player(self.device)
        self.detector = Detector()
        self.loop = AudioLoop(self.device, self.player, self.detector, self.detector,
                              silence_frames=2)

    def start_turn(self):
        self.loop.enable()
        self.assertFalse(self.device.opened)
        self.loop.connect()
        self.loop.frame(frame(1), 0)
        self.loop.frame(frame(2), 0.16)
        self.loop.frame(frame(2), 0.32)
        self.loop.frame(frame(0), 0.48)
        return self.loop.frame(frame(0), 0.64)

    def test_capture_is_closed_before_upload_and_until_playback_finishes(self):
        turn = self.start_turn()
        self.assertFalse(self.device.opened)
        with wave.open(io.BytesIO(turn.audio_wav), "rb") as audio:
            self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()),
                             (1, 2, 16000))
            self.assertEqual(audio.readframes(audio.getnframes()),
                             frame(2) + frame(2) + frame(0) + frame(0))
        playing = self.loop.reply(turn.generation, b"reply")
        self.assertEqual(self.player.played, [b"reply"])
        self.assertFalse(self.device.opened)
        self.assertIsNone(self.loop.frame(frame(1), 1))
        self.loop.playback_finished(playing, 2)
        self.assertTrue(self.device.opened)
        self.assertIs(self.loop.state.state, State.FOLLOW_UP)

    def test_mute_and_disconnect_prevent_delayed_audio_from_playing(self):
        turn = self.start_turn()
        self.loop.mute()
        self.assertIsNone(self.loop.reply(turn.generation, b"late"))
        self.assertEqual(self.player.played, [])
        self.loop.disconnect()
        self.loop.unmute()
        self.assertFalse(self.device.opened)

    def test_expired_speech_is_discarded(self):
        self.loop.enable()
        self.loop.connect()
        self.loop.frame(frame(1), 0)
        self.loop.frame(frame(2), 0.16)
        self.loop.tick(21)
        self.assertIs(self.loop.state.state, State.WAITING)
        self.assertEqual(self.loop._frames, [])

    def test_memory_is_bounded_even_if_clock_does_not_advance(self):
        self.loop.state = VoiceState(Limits(1, 1, 1))
        self.loop.enable()
        self.loop.connect()
        self.loop.frame(frame(1), 0)
        self.loop.frame(frame(2), 0)
        for _ in range(12):
            self.assertIsNone(self.loop.frame(frame(2), 0))
        self.assertIs(self.loop.state.state, State.DISCONNECTED)
        self.assertFalse(self.device.opened)
        self.assertEqual(self.loop._frames, [])

    def test_min_speech_frames_discards_transient_click(self):
        loop = AudioLoop(self.device, self.player, self.detector, self.detector,
                         silence_frames=1, min_speech_frames=2)
        loop.enable()
        loop.connect()
        loop.frame(frame(1), 0)
        self.assertIsNone(loop.frame(frame(2), 0.16))
        self.assertIsNone(loop.frame(frame(0), 0.32))
        self.assertIs(loop.state.state, State.WAITING)
        self.assertTrue(self.device.opened)


if __name__ == "__main__":
    unittest.main()
