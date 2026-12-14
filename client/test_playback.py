import time
import unittest
from io import BytesIO
import wave
import numpy as np

from playback import SoundDevicePlayer


class AudioFile:
    samplerate = 16000
    channels = 1
    length = 400

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, **kwargs):
        return np.zeros((min(self.length, kwargs["frames"]), self.channels), np.int16)


class SoundFile:
    def __init__(self):
        self.audio = AudioFile()

    def SoundFile(self, source):
        return self.audio


class Output:
    def __init__(self):
        self.closed = False
        self.output = bytearray()

    def start(self):
        pass

    def write(self, data):
        self.output.extend(data)
        return False

    def stop(self):
        pass

    def close(self):
        self.closed = True


class SoundDevice:
    def RawOutputStream(self, **kwargs):
        self.options = kwargs
        self.output = Output()
        return self.output


class PlaybackTest(unittest.TestCase):
    def test_underflow_is_reported_without_aborting_playback(self):
        class UnderflowOutput(Output):
            def write(self, data):
                super().write(data)
                return True

        class UnderflowDevice(SoundDevice):
            def RawOutputStream(self, **kwargs):
                self.output = UnderflowOutput()
                return self.output

        device = UnderflowDevice()
        player = SoundDevicePlayer("speaker", sounddevice=device, soundfile=SoundFile())
        with self.assertLogs("playback", level="WARNING"):
            player.start(b"encoded")
            for _ in range(100):
                if player.poll() is True:
                    break
                time.sleep(0.001)
            else:
                self.fail("underflow aborted playback")
        self.assertEqual(len(device.output.output), 800)
        self.assertTrue(device.output.closed)

    def test_decodes_and_plays_to_explicit_speaker(self):
        device, decoder = SoundDevice(), SoundFile()
        player = SoundDevicePlayer("room-speakers", sounddevice=device, soundfile=decoder)
        player.start(b"encoded audio")
        result = None
        for _ in range(100):
            result = player.poll()
            if result is not None:
                break
            time.sleep(0.001)
        self.assertTrue(result)
        self.assertEqual(device.options["device"], "room-speakers")
        self.assertEqual(len(device.output.output), 800)
        self.assertTrue(device.output.closed)

    def test_rejects_long_or_invalid_audio(self):
        decoder = SoundFile()
        decoder.audio.length = 16001
        player = SoundDevicePlayer("speaker", sounddevice=SoundDevice(),
                                   soundfile=decoder, max_seconds=1)
        with self.assertRaises(ValueError):
            player.start(b"encoded")
        with self.assertRaises(ValueError):
            SoundDevicePlayer("", sounddevice=SoundDevice(), soundfile=decoder)

    def test_real_soundfile_decoder_reads_in_memory_wav(self):
        try:
            import soundfile
        except ImportError:
            self.skipTest("soundfile is not installed")
        output = BytesIO()
        with wave.open(output, "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(b"\x00\x00" * 400)
        device = SoundDevice()
        player = SoundDevicePlayer("speaker", sounddevice=device, soundfile=soundfile)
        player.start(output.getvalue())
        for _ in range(100):
            if player.poll() is True:
                break
            time.sleep(0.001)
        else:
            self.fail("playback did not finish")
        self.assertEqual(len(device.output.output), 800)

    def test_real_soundfile_decoder_reads_streaming_provider_mp3_fixture(self):
        try:
            import soundfile
        except ImportError:
            self.skipTest("soundfile is not installed")
        # Same silent MPEG-2 frames used by the host browser voice fixture.
        frame = bytes([0xff, 0xf3, 0x84, 0xc4]) + bytes(188)
        device = SoundDevice()
        player = SoundDevicePlayer("speaker", sounddevice=device, soundfile=soundfile)
        player.start(frame * 150)
        for _ in range(100):
            if player.poll() is True:
                break
            time.sleep(0.001)
        else:
            self.fail("playback did not finish")
        self.assertEqual(device.options["samplerate"], 24000)
        self.assertGreater(len(device.output.output), 0)


if __name__ == "__main__":
    unittest.main()
