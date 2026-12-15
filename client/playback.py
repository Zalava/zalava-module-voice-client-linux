"""Bounded in-memory speech decoding and explicit local speaker playback."""

from io import BytesIO
import logging
from threading import Event, Thread


class SoundDevicePlayer:
    def __init__(self, device, *, sounddevice=None, soundfile=None, max_seconds=60):
        if device is None or isinstance(device, str) and not device.strip():
            raise ValueError("an explicit speaker device is required")
        if max_seconds <= 0 or max_seconds > 120:
            raise ValueError("invalid playback duration limit")
        if sounddevice is None:
            import sounddevice
        if soundfile is None:
            import soundfile
        self._device = device
        self._sounddevice = sounddevice
        self._soundfile = soundfile
        self._max_seconds = max_seconds
        self._stop = Event()
        self._worker = None
        self._result = None

    def start(self, audio):
        if self._worker is not None:
            raise RuntimeError("playback already active")
        if not audio or len(audio) > 16 * 1024 * 1024:
            raise ValueError("invalid or oversized speech audio")
        with self._soundfile.SoundFile(BytesIO(audio)) as source:
            rate, channels = source.samplerate, source.channels
            if not 8000 <= rate <= 96000 or channels not in (1, 2):
                raise ValueError("unsupported speaker audio format")
            max_frames = rate * self._max_seconds
            samples = source.read(frames=max_frames + 1, dtype="int16", always_2d=True)
            if len(samples) == 0 or len(samples) > max_frames:
                raise ValueError("speaker audio exceeds the duration limit or is empty")
        self._stop.clear()
        self._result = None
        self._worker = Thread(target=self._play, args=(samples, rate, channels), daemon=True)
        self._worker.start()

    def _play(self, samples, rate, channels):
        try:
            stream = self._sounddevice.RawOutputStream(
                samplerate=rate, channels=channels, dtype="int16", device=self._device)
            try:
                stream.start()
                for offset in range(0, len(samples), max(1, rate // 10)):
                    if self._stop.is_set():
                        break
                    chunk = samples[offset:offset + max(1, rate // 10)].tobytes()
                    if stream.write(chunk):
                        logging.getLogger(__name__).warning("Speaker output underflow")
                stream.stop()
            finally:
                stream.close()
            self._result = False if self._stop.is_set() else True
        except Exception as error:
            self._result = error

    def poll(self):
        """Return None while active, True on completion, or raise on failure."""
        if self._worker is None or self._worker.is_alive():
            return None
        self._worker.join()
        self._worker = None
        result, self._result = self._result, None
        if isinstance(result, Exception):
            raise RuntimeError("speech playback failed") from result
        return result

    def stop(self):
        if self._worker is None:
            return
        self._stop.set()
        self._worker.join(timeout=3)
        if self._worker.is_alive():
            raise RuntimeError("speaker did not stop; capture must remain disabled")
        self._worker = None
        self._result = None
