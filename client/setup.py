#!/usr/bin/env python3
"""Install, pair and control the local Linux room voice client."""

import argparse
import getpass
import hashlib
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import venv
import warnings

from room_transport import RoomTransport

SOURCE = Path(__file__).resolve().parent
HOME = Path.home()
CLIENT = HOME / ".local/share/zalava-voice"
CONFIG = HOME / ".config/zalava-voice"
SERVICE = HOME / ".config/systemd/user/zalava-voice.service"
AUDIO = HOME / ".config/pipewire/pipewire.conf.d/zalava-aec.conf"
OWW = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
MODELS = {
    "wake.onnx": (OWW + "hey_jarvis_v0.1.onnx", "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb"),
    "embedding_model.onnx": (OWW + "embedding_model.onnx", "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f"),
    "melspectrogram.onnx": (OWW + "melspectrogram.onnx", "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f"),
    "silero.onnx": ("https://raw.githubusercontent.com/snakers4/silero-vad/5cd7945676eb32225748052e2e6a0580e4686a08/src/silero_vad/data/silero_vad.onnx", "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"),
}


def run(*args):
    subprocess.run(args, check=True)


def private_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".voice-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(data)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def download(url, digest, target):
    # Never replace an existing model: custom files and upgrades are user-owned.
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Existing model differs: {target}; move it aside before installing")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as response:
        payload = response.read(16 * 1024 * 1024 + 1)
    if len(payload) > 16 * 1024 * 1024 or hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError(f"Model checksum mismatch: {target.name}")
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=".model-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(payload)
        os.replace(name, target)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def install(accept_license):
    if not accept_license:
        raise ValueError("Read the pretrained model license, then repeat with --accept-model-license")
    if sys.version_info < (3, 14):
        raise ValueError("Python 3.14 or newer is required for the pinned client dependencies")
    if CLIENT.exists() and SOURCE != CLIENT.resolve():
        installed_setup = CLIENT / "setup.py"
        if not installed_setup.is_file() or installed_setup.read_bytes() != Path(__file__).read_bytes():
            raise ValueError(f"{CLIENT} already exists; preserve or move it before installing")
    if not CLIENT.exists():
        shutil.copytree(SOURCE, CLIENT, ignore=shutil.ignore_patterns("venv", "__pycache__", "models", ".gitignore"))
    for name, (url, digest) in MODELS.items():
        download(url, digest, CLIENT / "models" / name)
    python = CLIENT / "venv/bin/python"
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(CLIENT / "venv")
    run(str(python), "-m", "pip", "install", "--only-binary=:all:", "-r", str(CLIENT / "requirements.txt"))
    run(str(python), "-m", "pip", "install", "--only-binary=:all:", "--no-deps", "openwakeword==0.6.0")
    if not (CONFIG / "mode").exists():
        private_write(CONFIG / "mode", "disabled\n")
    SERVICE.parent.mkdir(parents=True, exist_ok=True)
    if SERVICE.exists() and SERVICE.read_bytes() != (CLIENT / "zalava-voice.service").read_bytes():
        raise ValueError(f"Existing service differs: {SERVICE}; review it before installing")
    shutil.copyfile(CLIENT / "zalava-voice.service", SERVICE)
    run("systemctl", "--user", "daemon-reload")
    print("Installed. Run pair, audio and start when ready; existing listening mode is preserved.")


def quote_env(value):
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Configuration must not contain control characters")
    return chr(34) + value.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34)) + chr(34)


def pair(origin, room, certificate, token):
    RoomTransport(origin, room, token)
    if certificate:
        cert = Path(certificate).expanduser().resolve(strict=True)
        if not cert.is_file():
            raise ValueError("Certificate must be a regular file")
    else:
        cert = None
    lines = ["ORIGIN=" + quote_env(origin), "ROOM=" + quote_env(room)]
    if cert:
        lines.append("SSL_CERT_FILE=" + quote_env(str(cert)))
    private_write(CONFIG / "endpoint.env", "\n".join(lines) + "\n")
    private_write(CONFIG / "token", token)
    if not (CONFIG / "mode").exists():
        private_write(CONFIG / "mode", "disabled\n")
    print("Paired. Restart the service to load the new credential: systemctl --user restart zalava-voice.service")


def audio(restart):
    source = CLIENT / "zalava-aec.conf"
    AUDIO.parent.mkdir(parents=True, exist_ok=True)
    if AUDIO.exists() and AUDIO.read_bytes() != source.read_bytes():
        raise ValueError(f"Existing audio configuration differs: {AUDIO}; review it first")
    shutil.copyfile(source, AUDIO)
    if restart:
        run("systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber")
    else:
        print("Audio configuration installed. Restart PipeWire when it is safe to interrupt audio.")


def diagnose(seconds, graph_only, wake_threshold, vad_threshold, as_json):
    if not math.isfinite(seconds) or not 1.0 <= seconds <= 300.0:
        raise ValueError("seconds must be between 1 and 300")
    if not math.isfinite(wake_threshold) or not 0 < wake_threshold <= 1:
        raise ValueError("wake threshold must be greater than zero and at most one")
    if not math.isfinite(vad_threshold) or not 0 < vad_threshold <= 1:
        raise ValueError("vad threshold must be greater than zero and at most one")
    python = CLIENT / "venv/bin/python"
    script = CLIENT / "diagnose.py"
    command = [
        str(python), "-B", str(script),
        "--seconds", str(seconds),
        "--wake-threshold", str(wake_threshold),
        "--vad-threshold", str(vad_threshold),
    ]
    if graph_only:
        command.append("--graph-only")
    else:
        models = CLIENT / "models"
        command.extend([
            "--wake", str(models / "wake.onnx"),
            "--mel", str(models / "melspectrogram.onnx"),
            "--embedding", str(models / "embedding_model.onnx"),
            "--vad", str(models / "silero.onnx"),
        ])
    if as_json:
        command.append("--json")
    run(*command)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    setup = sub.add_parser("install", help="install client, dependencies and Hey Jarvis models")
    setup.add_argument("--accept-model-license", action="store_true", help="confirm noncommercial model license")
    pairing = sub.add_parser("pair", help="securely enter a room credential")
    pairing.add_argument("--origin", required=True)
    pairing.add_argument("--room", required=True)
    pairing.add_argument("--certificate", help="trusted server certificate for a private HTTPS endpoint")
    audio_parser = sub.add_parser("audio", help="install echo-cancellation configuration")
    audio_parser.add_argument("--restart", action="store_true", help="restart audio services now")
    diag = sub.add_parser("diagnose", help="inspect PipeWire routing and optional in-memory mic scores")
    diag.add_argument("--seconds", type=float, default=15.0)
    diag.add_argument("--graph-only", action="store_true")
    diag.add_argument("--wake-threshold", type=float, default=0.5)
    diag.add_argument("--vad-threshold", type=float, default=0.5)
    diag.add_argument("--json", action="store_true")
    sensitivity = sub.add_parser("sensitivity", help="set the wake detection threshold")
    sensitivity.add_argument("threshold", type=float)
    for name in ("enable", "mute", "disable", "start", "status"):
        sub.add_parser(name)
    args = parser.parse_args()
    try:
        if args.action == "install":
            install(args.accept_model_license)
        elif args.action == "pair":
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("Room credential (not shown): ").strip()
            pair(args.origin, args.room, args.certificate, token)
        elif args.action == "audio":
            audio(args.restart)
        elif args.action == "diagnose":
            diagnose(args.seconds, args.graph_only, args.wake_threshold, args.vad_threshold, args.json)
        elif args.action == "sensitivity":
            if not math.isfinite(args.threshold) or not 0 < args.threshold <= 1:
                raise ValueError("wake threshold must be greater than zero and at most one")
            private_write(CONFIG / "wake-threshold", str(args.threshold) + "\n")
            print("Wake threshold saved. Restart the service to apply it.")
        elif args.action == "start":
            run("systemctl", "--user", "enable", "--now", "zalava-voice.service")
        elif args.action == "status":
            run("systemctl", "--user", "status", "zalava-voice.service", "--no-pager")
        else:
            private_write(CONFIG / "mode", {"enable": "enabled", "mute": "muted", "disable": "disabled"}[args.action] + "\n")
            print("Mode: " + args.action)
    except (OSError, ValueError, subprocess.SubprocessError, getpass.GetPassWarning) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
