import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import setup


class GuidedSetupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "config"
        self.client = self.root / "client"
        self.service = self.root / "systemd/voice.service"
        self.audio = self.root / "pipewire/echo.conf"
        for name, value in (("CONFIG", self.config), ("CLIENT", self.client),
                            ("SERVICE", self.service), ("AUDIO", self.audio)):
            patcher = patch.object(setup, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_pair_keeps_credential_private_and_preserves_mode(self):
        self.config.mkdir()
        (self.config / "mode").write_text("muted\n")
        cert = self.root / "localhost certificate.pem"
        cert.write_text("fixture")
        setup.pair("https://localhost:8080", "living-room", str(cert), "a" * 43)
        self.assertEqual("a" * 43, (self.config / "token").read_text())
        self.assertEqual(0o600, (self.config / "token").stat().st_mode & 0o777)
        self.assertEqual(0o600, (self.config / "endpoint.env").stat().st_mode & 0o777)
        self.assertEqual("muted\n", (self.config / "mode").read_text())
        self.assertIn("SSL_CERT_FILE=", (self.config / "endpoint.env").read_text())
        self.assertNotIn("a" * 43, (self.config / "endpoint.env").read_text())

    def test_invalid_pair_does_not_change_existing_credential(self):
        self.config.mkdir()
        (self.config / "token").write_text("original")
        with self.assertRaises(ValueError):
            setup.pair("http://localhost:8080", "living-room", None, "a" * 43)
        self.assertEqual("original", (self.config / "token").read_text())
        self.assertFalse((self.config / "endpoint.env").exists())

    def test_download_rejects_bad_content_and_preserves_existing_model(self):
        target = self.root / "models/wake.onnx"
        with patch.object(setup.urllib.request, "urlopen", return_value=io.BytesIO(b"wrong")):
            with self.assertRaisesRegex(ValueError, "checksum"):
                setup.download("https://example.test/model", "0" * 64, target)
        self.assertFalse(target.exists())
        target.write_bytes(b"my custom model")
        with self.assertRaisesRegex(ValueError, "Existing model differs"):
            setup.download("https://example.test/model", "0" * 64, target)
        self.assertEqual(b"my custom model", target.read_bytes())

    def test_audio_does_not_replace_custom_configuration_or_restart_without_request(self):
        self.client.mkdir()
        (self.client / "zalava-aec.conf").write_text("approved")
        with patch.object(setup, "run") as run:
            setup.audio(False)
            self.assertEqual("approved", self.audio.read_text())
            run.assert_not_called()
            self.audio.write_text("custom")
            with self.assertRaisesRegex(ValueError, "differs"):
                setup.audio(True)
            run.assert_not_called()
            self.assertEqual("custom", self.audio.read_text())

    def test_sensitivity_persists_without_touching_pairing(self):
        self.config.mkdir()
        (self.config / "token").write_text("preserved")
        with patch("sys.argv", ["setup.py", "sensitivity", "0.15"]):
            self.assertEqual(0, setup.main())
        self.assertEqual("0.15\n", (self.config / "wake-threshold").read_text())
        self.assertEqual("preserved", (self.config / "token").read_text())
        with patch("sys.argv", ["setup.py", "sensitivity", "nan"]):
            self.assertEqual(1, setup.main())
        self.assertEqual("0.15\n", (self.config / "wake-threshold").read_text())

    def test_install_can_resume_and_preserves_existing_mode(self):
        source = self.root / "archive"
        source.mkdir()
        for name in ("setup.py", "zalava-voice.service", "requirements.txt"):
            (source / name).write_bytes((setup.SOURCE / name).read_bytes())
        self.config.mkdir()
        (self.config / "mode").write_text("muted\n")
        with (patch.object(setup, "SOURCE", source),
              patch.object(setup, "download"), patch.object(setup, "run") as run,
              patch.object(setup.venv, "EnvBuilder") as builder):
            setup.install(True)
            setup.install(True)
        self.assertTrue((self.client / "setup.py").is_file())
        self.assertTrue(self.service.is_file())
        self.assertEqual("muted\n", (self.config / "mode").read_text())
        self.assertEqual(2, builder.call_count)
        self.assertTrue(run.called)

    def test_install_requires_license_and_preserves_existing_client(self):
        with self.assertRaisesRegex(ValueError, "license"):
            setup.install(False)
        self.client.mkdir()
        (self.client / "keep").write_text("existing")
        with self.assertRaisesRegex(ValueError, "already exists"):
            setup.install(True)
        self.assertEqual("existing", (self.client / "keep").read_text())

    def test_diagnose_invokes_venv_without_touching_pairing_or_mode(self):
        self.config.mkdir()
        (self.config / "token").write_text("preserved")
        (self.config / "mode").write_text("muted\n")
        with patch.object(setup, "run") as run:
            with patch("sys.argv", ["setup.py", "diagnose", "--graph-only", "--json"]):
                self.assertEqual(0, setup.main())
            args = run.call_args.args
            self.assertEqual(str(self.client / "venv/bin/python"), args[0])
            self.assertIn(str(self.client / "diagnose.py"), args)
            self.assertIn("--graph-only", args)
            self.assertIn("--json", args)
            self.assertNotIn("--wake", args)
            with patch("sys.argv", ["setup.py", "diagnose", "--seconds", "10"]):
                self.assertEqual(0, setup.main())
            self.assertIn("--wake", run.call_args.args)
            self.assertIn(str(self.client / "models/silero.onnx"), run.call_args.args)
            with patch("sys.argv", ["setup.py", "diagnose", "--seconds", "0"]):
                self.assertEqual(1, setup.main())
        self.assertEqual("preserved", (self.config / "token").read_text())
        self.assertEqual("muted\n", (self.config / "mode").read_text())


if __name__ == "__main__":
    unittest.main()
