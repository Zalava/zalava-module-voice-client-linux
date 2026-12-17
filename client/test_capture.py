import unittest

from capture import CaptureOverflowError, SoundDeviceCapture


class Stream:
    def __init__(self):
        self.started = False
        self.closed = False
        self.overflow = False

    def start(self):
        self.started = True

    def read(self, samples):
        assert samples == 2560
        return b"pcm", self.overflow

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True


class SoundDevice:
    def __init__(self):
        self.stream = Stream()

    def RawInputStream(self, **kwargs):
        self.options = kwargs
        return self.stream


class CaptureTest(unittest.TestCase):
    def test_explicit_device_and_pcm_format(self):
        sounddevice = SoundDevice()
        capture = SoundDeviceCapture("echo-cancel-source", sounddevice)
        capture.open()
        self.assertEqual(sounddevice.options["device"], "echo-cancel-source")
        self.assertEqual(sounddevice.options["samplerate"], 16000)
        self.assertEqual(sounddevice.options["dtype"], "int16")
        self.assertEqual(capture.read(), b"pcm")
        capture.close()
        self.assertTrue(sounddevice.stream.closed)
        with self.assertRaises(RuntimeError):
            capture.read()

    def test_overflow_closes_capture_and_does_not_return_audio(self):
        sounddevice = SoundDevice()
        capture = SoundDeviceCapture("source", sounddevice)
        capture.open()
        sounddevice.stream.overflow = True
        with self.assertRaises(CaptureOverflowError):
            capture.read()
        self.assertTrue(sounddevice.stream.closed)

    def test_rejects_default_device(self):
        with self.assertRaises(ValueError):
            SoundDeviceCapture("  ", SoundDevice())


if __name__ == "__main__":
    unittest.main()
