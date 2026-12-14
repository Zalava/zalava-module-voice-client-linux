import unittest
from voice_state import Limits, State, VoiceState


class VoiceStateTest(unittest.TestCase):
    def test_wake_speech_playback_and_bounded_follow_up(self):
        voice = VoiceState(Limits(3, 10, 4))
        voice.reconnect()
        wake_generation = voice.enable()
        listening = voice.wake(wake_generation, 1, 1)
        self.assertTrue(voice.speech_start(listening, 2))
        processing = voice.speech_end(listening, 3)
        self.assertFalse(voice.capturing)
        speaking = voice.play(processing)
        self.assertFalse(voice.capturing)
        follow_up = voice.playback_finished(speaking, 4)
        self.assertTrue(voice.capturing)
        self.assertTrue(voice.speech_start(follow_up, 5))
        self.assertIs(voice.state, State.LISTENING)
        self.assertIsNotNone(voice.speech_end(voice.generation, 6))

    def test_mute_and_disable_invalidate_late_results(self):
        voice = VoiceState()
        voice.reconnect()
        wake = voice.enable()
        listening = voice.wake(wake, 0, 0)
        self.assertTrue(voice.speech_start(listening, 1))
        processing = voice.speech_end(listening, 2)
        voice.mute()
        self.assertFalse(voice.capturing)
        self.assertIsNone(voice.play(processing))
        current = voice.unmute()
        self.assertIsNone(voice.wake(wake, 3, 3))
        self.assertIsNotNone(voice.wake(current, 3, 3))
        voice.disable()
        voice.unmute()
        self.assertIs(voice.state, State.DISABLED)
        self.assertFalse(voice.capturing)

    def test_late_wake_follow_up_and_unfinished_speech_expire(self):
        voice = VoiceState(Limits(2, 3, 4))
        voice.reconnect()
        wake = voice.enable()
        self.assertIsNone(voice.wake(wake, 0, 1))
        self.assertIsNone(voice.wake(wake, 2, 1))
        listen = voice.wake(wake, 0, 0)
        self.assertFalse(voice.speech_start(listen, 2))
        self.assertIs(voice.state, State.WAITING)
        self.assertIsNone(voice.wake(wake, 2, 2))
        listen = voice.wake(voice.generation, 3, 3)
        self.assertTrue(voice.speech_start(listen, 4))
        self.assertIsNone(voice.speech_end(listen, 7))
        self.assertIs(voice.state, State.WAITING)

    def test_disconnect_suspends_capture_and_rejects_late_callbacks(self):
        voice = VoiceState()
        voice.reconnect()
        waiting = voice.enable()
        voice.disconnect()
        self.assertFalse(voice.capturing)
        self.assertIsNone(voice.wake(waiting, 1, 1))
        self.assertIs(voice.state, State.DISCONNECTED)
        resumed = voice.reconnect()
        self.assertIsNotNone(voice.wake(resumed, 2, 2))
        voice.mute()
        voice.disconnect()
        voice.unmute()
        self.assertIs(voice.state, State.DISCONNECTED)
        self.assertFalse(voice.capturing)
        voice.reconnect()
        self.assertIs(voice.state, State.WAITING)

    def test_limits_must_be_positive(self):
        with self.assertRaises(ValueError):
            Limits(follow_up_seconds=0)


if __name__ == "__main__":
    unittest.main()
