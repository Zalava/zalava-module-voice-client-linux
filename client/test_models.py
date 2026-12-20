import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import numpy as np

from audio_loop import FRAME_BYTES
from models import OpenWakeWord, SileroVad


class FakeWake:
    def __init__(self):
        self.calls = 0
        self.resets = 0

    def predict(self, samples):
        assert samples.shape == (1280,)
        self.calls += 1
        return {"wake": 0.9 if self.calls % 2 else 0.1}

    def reset(self):
        self.resets += 1


class FakeVad:
    def __init__(self):
        self.calls = []

    def run(self, names, inputs):
        assert names == ["output", "stateN"]
        self.calls.append({name: value.copy() for name, value in inputs.items()})
        return np.array([[0.7]], np.float32), inputs["state"] + 1


class ModelTest(unittest.TestCase):
    def test_wake_checks_both_blocks_and_resets(self):
        model = FakeWake()
        detector = OpenWakeWord(model)
        self.assertEqual(detector.score(bytes(FRAME_BYTES)), 0.9)
        self.assertEqual(model.calls, 2)
        self.assertTrue(detector.wake(bytes(FRAME_BYTES)))
        self.assertEqual(model.calls, 4)
        detector.reset()
        self.assertEqual(model.resets, 1)

    def test_vad_carries_state_and_uses_previous_context_then_resets(self):
        session = FakeVad()
        detector = SileroVad(session)
        pcm = np.arange(2560, dtype="<i2").tobytes()
        self.assertAlmostEqual(detector.probability(pcm), 0.7, places=5)
        self.assertEqual(len(session.calls), 5)
        self.assertTrue(np.all(session.calls[0]["state"] == 0))
        self.assertTrue(np.all(session.calls[1]["state"] == 1))
        np.testing.assert_array_equal(session.calls[1]["input"][0, :64],
                                      np.arange(448, 512, dtype=np.float32) / 32768)
        detector.reset()
        self.assertTrue(detector.speech(bytes(FRAME_BYTES)))
        self.assertTrue(np.all(session.calls[5]["state"] == 0))
        self.assertTrue(np.all(session.calls[5]["input"] == 0))

    def test_rejects_bad_threshold_and_frame_size(self):
        with self.assertRaises(ValueError):
            OpenWakeWord(FakeWake(), float("nan"))
        with self.assertRaises(ValueError):
            SileroVad(FakeVad()).speech(b"short")

    def test_silero_from_file_uses_single_threaded_session_options(self):
        captured = {}
        valid = SimpleNamespace(
            get_inputs=lambda: [SimpleNamespace(name=name) for name in ("input", "state", "sr")],
            get_outputs=lambda: [SimpleNamespace(name=name) for name in ("output", "stateN")],
        )

        class FakeOptions:
            def __init__(self):
                self.intra_op_num_threads = 0
                self.inter_op_num_threads = 0

        def make_session(path, **kwargs):
            captured.update(kwargs)
            return valid

        runtime = SimpleNamespace(SessionOptions=FakeOptions, InferenceSession=make_session)
        with TemporaryDirectory() as directory:
            model = Path(directory) / "model.onnx"
            model.touch()
            with patch.dict("sys.modules", {"onnxruntime": runtime}):
                SileroVad.from_file(model)
        self.assertEqual(captured["sess_options"].intra_op_num_threads, 1)
        self.assertEqual(captured["sess_options"].inter_op_num_threads, 1)
        self.assertEqual(captured["providers"], ["CPUExecutionProvider"])

    def test_incompatible_silero_model_is_rejected_at_startup(self):
        legacy = SimpleNamespace(
            get_inputs=lambda: [SimpleNamespace(name=name) for name in ("input", "h", "c", "sr")],
            get_outputs=lambda: [SimpleNamespace(name=name) for name in ("output", "hn", "cn")],
        )
        runtime = SimpleNamespace(
            SessionOptions=lambda: SimpleNamespace(intra_op_num_threads=0, inter_op_num_threads=0),
            InferenceSession=lambda *args, **kwargs: legacy,
        )
        with TemporaryDirectory() as directory:
            model = Path(directory) / "model.onnx"
            model.touch()
            with patch.dict("sys.modules", {"onnxruntime": runtime}):
                with self.assertRaisesRegex(ValueError, "incompatible Silero"):
                    SileroVad.from_file(model)


if __name__ == "__main__":
    unittest.main()
