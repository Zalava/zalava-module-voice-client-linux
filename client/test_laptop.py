from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from audio_loop import AudioLoop
from client_loop import LaptopClientLoop
from laptop import Endpoint, build_client, read_token, read_wake_threshold, require_echo_nodes
from test_audio_loop import Detector, Player, frame
from test_client_loop import Capture
from voice_state import State


class EndpointTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.mode = Path(directory.name) / "mode"
        self.device = Capture()
        self.device.frames = [frame(0)] * 8
        self.audio = AudioLoop(self.device, Player(self.device), Detector(), Detector())
        self.transport = Mock()
        self.routes = Mock()
        self.client = LaptopClientLoop(self.audio, self.transport)
        self.addCleanup(self.client.close)
        self.now = 1
        self.endpoint = Endpoint(self.client, self.mode, check_routes=self.routes, clock=lambda: self.now)

    def test_explicit_enable_mute_and_restart(self):
        self.endpoint.step()
        self.assertFalse(self.device.opened)
        self.mode.write_text("enabled")
        self.endpoint.step()
        self.assertTrue(self.device.opened)
        self.mode.write_text("muted")
        self.endpoint.step()
        self.assertFalse(self.device.opened)
        self.assertEqual(self.audio.state.state, State.MUTED)
        self.client.close()
        fresh = LaptopClientLoop(AudioLoop(self.device, Player(self.device), Detector(), Detector()),
                                 self.transport)
        self.addCleanup(fresh.close)
        Endpoint(fresh, self.mode, check_routes=self.routes).step()
        self.assertEqual(fresh.audio.state.state, State.MUTED)
        self.transport.connect.assert_called_once()

    def test_disconnected_retries_after_delay_without_resending_audio(self):
        self.mode.write_text("enabled")
        self.transport.connect.side_effect = [ConnectionError(), None]
        self.endpoint.step()
        self.endpoint.step()
        self.assertFalse(self.device.opened)
        self.now += 11
        self.endpoint.step()
        self.assertTrue(self.device.opened)
        self.transport.turn.assert_not_called()

    def test_missing_aec_and_muting_during_handshake_prevent_capture(self):
        self.mode.write_text("enabled")
        self.routes.side_effect = RuntimeError()
        self.endpoint.step()
        self.transport.connect.assert_not_called()
        self.routes.side_effect = None
        self.now += 11
        self.transport.connect.side_effect = lambda: self.mode.write_text("muted")
        self.endpoint.step()
        self.assertFalse(self.device.opened)

    def test_wake_threshold_defaults_and_rejects_invalid_values(self):
        path = self.mode.with_name("wake-threshold")
        self.assertEqual(0.5, read_wake_threshold(path))
        path.write_text("0.15\n")
        self.assertEqual(0.15, read_wake_threshold(path))
        for invalid in ("nan", "inf", "0", "-0.1", "1.1", "not-a-number"):
            with self.subTest(invalid=invalid):
                path.write_text(invalid)
                with self.assertRaises(ValueError):
                    read_wake_threshold(path)

    def test_client_applies_saved_wake_threshold(self):
        self.mode.with_name("wake-threshold").write_text("0.15")
        credential = self.mode.with_name("token")
        credential.write_text("x" * 43)
        credential.chmod(0o600)
        args = SimpleNamespace(origin="https://localhost", room="test", credential=credential,
                               control=self.mode, wake=Path("wake"), mel=Path("mel"),
                               embedding=Path("embedding"), vad=Path("vad"))
        with (patch("laptop.OpenWakeWord.from_file") as wake,
              patch("laptop.SileroVad.from_file"), patch("laptop.SoundDeviceCapture"),
              patch("laptop.SoundDevicePlayer")):
            client = build_client(args)
            self.addCleanup(client.close)
            self.assertEqual(0.15, wake.call_args.kwargs["threshold"])
            override = build_client(SimpleNamespace(**vars(args), wake_threshold=0.25))
            self.addCleanup(override.close)
            self.assertEqual(0.25, wake.call_args.kwargs["threshold"])

    def test_credential_permissions(self):
        self.mode.write_text("x" * 43)
        self.mode.chmod(0o644)
        with self.assertRaises(PermissionError):
            read_token(self.mode)
        self.mode.chmod(0o600)
        self.assertEqual(read_token(self.mode), "x" * 43)

    @patch("laptop.subprocess.run")
    def test_missing_echo_nodes_fail_closed(self, run):
        run.return_value.stdout = b"[]"
        with self.assertRaises(RuntimeError):
            require_echo_nodes()

    def test_build_client_wires_defaults_and_rejects_invalid_timing(self):
        credential = self.mode.with_name("token")
        credential.write_text("x" * 43)
        credential.chmod(0o600)
        base = dict(origin="https://localhost", room="living-room", credential=credential,
                    control=self.mode, wake=Path("wake"), mel=Path("mel"),
                    embedding=Path("embedding"), vad=Path("vad"))
        with (patch("laptop.OpenWakeWord.from_file"), patch("laptop.SileroVad.from_file"),
              patch("laptop.SoundDeviceCapture"), patch("laptop.SoundDevicePlayer")):
            client = build_client(SimpleNamespace(**base))
            self.addCleanup(client.close)
            self.assertEqual(client.audio.state.limits.post_playback_seconds, 0.45)
            self.assertEqual(client.audio.state.limits.post_wake_seconds, 0.2)
            self.assertIsNotNone(client.audio.wake_cue)
            no_cue = build_client(SimpleNamespace(**base, no_wake_cue=True, wake_guard_frames=2))
            self.addCleanup(no_cue.close)
            self.assertIsNone(no_cue.audio.wake_cue)
            self.assertEqual(no_cue.audio.wake_guard_frames, 2)
            with self.assertRaises(ValueError):
                build_client(SimpleNamespace(**base, post_playback_seconds=-0.1))
            with self.assertRaises(ValueError):
                build_client(SimpleNamespace(**base, post_wake_seconds=10.0))
            with self.assertRaises(ValueError):
                build_client(SimpleNamespace(**base, wake_guard_frames=25))
