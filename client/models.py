"""Local wake-word and voice-activity adapters; no audio leaves this process."""

from pathlib import Path
import math

import numpy as np

from audio_loop import FRAME_BYTES, SAMPLE_RATE


def _threshold(value):
    if not math.isfinite(value) or not 0 < value <= 1:
        raise ValueError("threshold must be greater than zero and at most one")
    return value


class OpenWakeWord:
    def __init__(self, model, threshold=0.5):
        self.model = model
        self.threshold = _threshold(threshold)

    @classmethod
    def from_file(cls, path, *, melspectrogram, embedding, threshold=0.5):
        from openwakeword.model import Model

        path = Path(path).resolve(strict=True)
        mel = Path(melspectrogram).resolve(strict=True)
        embedding = Path(embedding).resolve(strict=True)
        if any(not model.is_file() or model.suffix.lower() != ".onnx"
               for model in (path, mel, embedding)):
            raise ValueError("wake word and feature models must be local ONNX files")
        model = Model(wakeword_models=[str(path)], inference_framework="onnx",
                      melspec_model_path=str(mel), embedding_model_path=str(embedding))
        return cls(model, threshold)

    def score(self, pcm):
        if len(pcm) != FRAME_BYTES:
            raise ValueError("unexpected PCM frame length")
        samples = np.frombuffer(pcm, dtype="<i2")
        # Two 80 ms predictions ensure short positive detections are not hidden
        # by a subsequent negative score in the same 160 ms frame.
        best = 0.0
        for offset in range(0, len(samples), 1280):
            scores = self.model.predict(samples[offset:offset + 1280])
            if scores:
                best = max(best, max(float(score) for score in scores.values()))
        return best

    def wake(self, pcm):
        return self.score(pcm) >= self.threshold

    def reset(self):
        self.model.reset()


class SileroVad:
    """Use the upstream 16 kHz ONNX state/context protocol."""

    def __init__(self, session, threshold=0.5):
        self.session = session
        self.threshold = _threshold(threshold)
        self.reset()

    @classmethod
    def from_file(cls, path, threshold=0.5):
        import onnxruntime

        path = Path(path).resolve(strict=True)
        if not path.is_file() or path.suffix.lower() != ".onnx":
            raise ValueError("voice activity model must be a local ONNX file")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        session = onnxruntime.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        if ({item.name for item in session.get_inputs()} != {"input", "state", "sr"}
                or not {"output", "stateN"}.issubset(
                    {item.name for item in session.get_outputs()})):
            raise ValueError("incompatible Silero ONNX model; use the 6.x state interface")
        return cls(session, threshold)

    def reset(self):
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)

    def probability(self, pcm):
        if len(pcm) != FRAME_BYTES:
            raise ValueError("unexpected PCM frame length")
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        best = 0.0
        for offset in range(0, len(samples), 512):
            chunk = samples[offset:offset + 512].reshape(1, 512)
            model_input = np.concatenate((self._context, chunk), axis=1)
            probability, self._state = self.session.run(
                ["output", "stateN"],
                {"input": model_input, "state": self._state,
                 "sr": np.asarray(SAMPLE_RATE, dtype=np.int64)},
            )
            self._context = chunk[:, -64:].copy()
            best = max(best, float(probability[0, 0]))
        return best

    def speech(self, pcm):
        return self.probability(pcm) >= self.threshold
