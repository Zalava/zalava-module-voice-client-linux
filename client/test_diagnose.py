import json
import struct
import unittest
from unittest.mock import patch

from audio_loop import FRAME_BYTES, FRAME_SAMPLES
from capture import CaptureOverflowError
import diagnose


def make_pcm(value):
    return struct.pack("<" + "h" * FRAME_SAMPLES, *([value] * FRAME_SAMPLES))


class FakeCapture:
    def __init__(self, items):
        self.items = list(items)
        self.opened = False
        self.closes = 0

    def open(self):
        self.opened = True

    def read(self):
        item = self.items.pop(0)
        if isinstance(item, Exception):
            if isinstance(item, CaptureOverflowError):
                self.opened = False
            raise item
        return item

    def close(self):
        self.opened = False
        self.closes += 1


class FakeWake:
    def __init__(self, scores):
        self.scores = list(scores)

    def score(self, pcm):
        return self.scores.pop(0) if self.scores else 0.0


class FakeVad:
    threshold = 0.5

    def __init__(self, probs):
        self.probs = list(probs)

    def probability(self, pcm):
        return self.probs.pop(0) if self.probs else 0.0


class DiagnoseTest(unittest.TestCase):
    def test_inspect_pipewire_graph_reports_links_and_bluetooth_warning(self):
        entries = [
            {
                "id": 10,
                "type": "PipeWire:Interface:Metadata",
                "props": {"metadata.name": "default"},
                "metadata": [
                    {"key": "default.audio.source", "value": {"name": "bluez_input.00:11:22"}},
                    {"key": "default.audio.sink", "value": {"name": "bluez_output.00:11:22"}},
                ],
            },
            {
                "id": 37,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "idle", "props": {"node.name": "zalava.capture", "media.class": "Stream/Input/Audio"}},
            },
            {
                "id": 38,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "suspended", "props": {"node.name": "zalava.source", "media.class": "Audio/Source"}},
            },
            {
                "id": 39,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "suspended", "props": {"node.name": "zalava.sink", "media.class": "Audio/Sink"}},
            },
            {
                "id": 40,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "idle", "props": {"node.name": "zalava.playback", "media.class": "Stream/Output/Audio"}},
            },
            {
                "id": 68,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "idle", "props": {"node.name": "alsa_input.internal", "media.class": "Audio/Source"}},
            },
            {
                "id": 67,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "idle", "props": {"node.name": "alsa_output.internal", "media.class": "Audio/Sink"}},
            },
            {"type": "PipeWire:Interface:Link", "info": {"output-node-id": 68, "input-node-id": 37}},
            {"type": "PipeWire:Interface:Link", "info": {"output-node-id": 40, "input-node-id": 67}},
        ]
        graph = diagnose.inspect_pipewire_graph(entries)
        self.assertEqual(graph["capture_inputs"], ["alsa_input.internal"])
        self.assertEqual(graph["playback_outputs"], ["alsa_output.internal"])
        self.assertEqual(graph["defaults"]["default.audio.source"], "bluez_input.00:11:22")
        self.assertTrue(any("Bluetooth" in warning for warning in graph["warnings"]))
        self.assertFalse(any("Missing required" in warning for warning in graph["warnings"]))

    def test_inspect_pipewire_graph_warns_when_echo_nodes_missing(self):
        graph = diagnose.inspect_pipewire_graph([])
        self.assertTrue(any("Missing required" in warning for warning in graph["warnings"]))

    def test_configured_only_bluetooth_default_does_not_warn(self):
        entries = [
            {
                "id": 47,
                "type": "PipeWire:Interface:Metadata",
                "props": {"metadata.name": "default"},
                "metadata": [
                    {"key": "default.configured.audio.source", "value": {"name": "bluez_input.00:11:22"}},
                    {"key": "default.configured.audio.sink", "value": {"name": "bluez_output.00:11:22"}},
                    {"key": "default.audio.source", "value": {"name": "alsa_input.internal"}},
                    {"key": "default.audio.sink", "value": {"name": "alsa_output.internal"}},
                ],
            },
            {
                "id": 38,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "suspended", "props": {"node.name": "zalava.source", "media.class": "Audio/Source"}},
            },
            {
                "id": 39,
                "type": "PipeWire:Interface:Node",
                "info": {"state": "suspended", "props": {"node.name": "zalava.sink", "media.class": "Audio/Sink"}},
            },
        ]
        graph = diagnose.inspect_pipewire_graph(entries)
        self.assertEqual(graph["defaults"]["default.configured.audio.source"], "bluez_input.00:11:22")
        self.assertEqual(graph["defaults"]["default.audio.source"], "alsa_input.internal")
        self.assertEqual(graph["warnings"], [])

    def test_analyze_frame_computes_silence_level_and_clipping(self):
        silence = diagnose.analyze_frame(bytes(FRAME_BYTES))
        self.assertEqual(silence["rms_dbfs"], diagnose.SILENCE_DBFS)
        self.assertEqual(silence["clipped"], 0)
        loud = diagnose.analyze_frame(make_pcm(32767))
        self.assertEqual(loud["peak"], 32767)
        self.assertEqual(loud["clipped"], FRAME_SAMPLES)
        self.assertAlmostEqual(loud["rms_dbfs"], 0.0, delta=0.05)
        with self.assertRaises(ValueError):
            diagnose.analyze_frame(b"x")

    def test_run_capture_diagnostic_aggregates_windows_and_recovers_overflow(self):
        now = [0.0]

        def clock():
            return now[0]

        class SteppingCapture(FakeCapture):
            def read(self):
                now[0] += 3.0
                return super().read()

        capture = SteppingCapture([
            make_pcm(1000),
            CaptureOverflowError("dropped"),
            make_pcm(32767),
            make_pcm(0),
        ])
        wake = FakeWake([0.1, 0.35, 0.05])
        vad = FakeVad([0.2, 0.8, 0.0])
        report = diagnose.run_capture_diagnostic(
            capture, wake, vad, seconds=10.0, clock=clock, window_seconds=5.0
        )
        self.assertFalse(capture.opened)
        self.assertEqual(capture.closes, 1)
        self.assertEqual(report["frames"], 3)
        self.assertEqual(report["overflows"], 1)
        self.assertEqual(report["wake_max_score"], 0.35)
        self.assertEqual(report["wake_threshold_hits"], {"0.5": 0, "0.3": 1, "0.15": 1, "0.05": 3})
        self.assertEqual(report["vad_speech_frames"], 1)
        self.assertEqual(len(report["windows"]), 3)
        text = diagnose.format_report({"graph": diagnose.inspect_pipewire_graph([]), "capture": report})
        self.assertIn("no audio saved", text)
        self.assertIn("Wake max score: 0.35", text)

    def test_run_capture_diagnostic_closes_on_error_and_validates_seconds(self):
        capture = FakeCapture([RuntimeError("device gone")])
        with self.assertRaises(RuntimeError):
            diagnose.run_capture_diagnostic(capture, FakeWake([]), FakeVad([]), seconds=2.0)
        self.assertFalse(capture.opened)
        self.assertEqual(capture.closes, 1)
        with self.assertRaises(ValueError):
            diagnose.run_capture_diagnostic(capture, FakeWake([]), FakeVad([]), seconds=0.5)

    def test_main_graph_only_outputs_json_without_loading_models(self):
        with patch("diagnose.subprocess.run") as run:
            run.return_value.stdout = json.dumps([]).encode("utf-8")
            with patch("builtins.print") as printer:
                code = diagnose.main(["--graph-only", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(printer.call_args.args[0])
        self.assertIn("graph", payload)
        self.assertNotIn("capture", payload)


if __name__ == "__main__":
    unittest.main()
