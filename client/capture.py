"""Explicitly selected local PortAudio microphone capture."""

from audio_loop import FRAME_SAMPLES, SAMPLE_RATE


class CaptureOverflowError(RuntimeError):
    """Raised when PortAudio reports dropped samples and closes the active stream."""


class SoundDeviceCapture:
    def __init__(self, device, sounddevice=None):
        if device is None or isinstance(device, str) and not device.strip():
            raise ValueError("an explicit echo-cancelled microphone device is required")
        if sounddevice is None:
            import sounddevice
        self._sounddevice = sounddevice
        self._device = device
        self._stream = None

    def open(self):
        if self._stream is not None:
            raise RuntimeError("capture is already open")
        stream = self._sounddevice.RawInputStream(
            samplerate=SAMPLE_RATE, blocksize=FRAME_SAMPLES, device=self._device,
            channels=1, dtype="int16",
        )
        try:
            stream.start()
        except Exception:
            stream.close()
            raise
        self._stream = stream

    def read(self):
        if self._stream is None:
            raise RuntimeError("capture is not open")
        data, overflowed = self._stream.read(FRAME_SAMPLES)
        if overflowed:
            self.close()
            raise CaptureOverflowError("microphone overflow; discarded incomplete audio")
        return bytes(data)

    def close(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()
