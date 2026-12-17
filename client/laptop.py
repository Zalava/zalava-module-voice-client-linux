"""Headless room endpoint. Only an explicit persistent 'enabled' opens capture."""

import argparse
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
from time import monotonic, sleep

from audio_loop import AudioLoop
from capture import SoundDeviceCapture
from client_loop import LaptopClientLoop
from models import OpenWakeWord, SileroVad
from playback import SoundDevicePlayer
from room_transport import RoomTransport
from voice_state import State


def control(path):
    try:
        mode = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "disabled"
    return mode if mode in {"enabled", "muted"} else "disabled"


def read_token(path):
    with path.open("r", encoding="ascii") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 45):
            raise PermissionError("use a private owner-only room credential file")
        return source.read(46).strip()


def require_echo_nodes():
    graph = subprocess.run(["pw-dump"], capture_output=True, check=True, timeout=4)
    nodes = set()
    for entry in json.loads(graph.stdout):
        if entry.get("type") == "PipeWire:Interface:Node":
            props = entry["info"]["props"]
            nodes.add((props.get("node.name"), props.get("media.class")))
    if not {("zalava.source", "Audio/Source"), ("zalava.sink", "Audio/Sink")} <= nodes:
        raise RuntimeError("echo cancellation nodes unavailable")


class Endpoint:
    def __init__(self, client, mode_path, *, check_routes=require_echo_nodes, clock=monotonic):
        self.client = client
        self.mode_path = mode_path
        self.clock = clock
        self.check_routes = check_routes
        self.retry_at = 0
        self.previous = None

    def step(self):
        state = self.client.audio.state
        mode = control(self.mode_path)
        if mode != "enabled":
            if state.connected:
                self.client.command("disconnect")
            if mode == "muted" and state.state is not State.MUTED:
                self.client.command("enable")
                self.client.command("mute")
            if mode == "disabled" and state.state is not State.DISABLED:
                self.client.command("disable")
            self.retry_at = 0
        elif not state.connected and self.clock() >= self.retry_at:
            self.retry_at = self.clock() + 10
            self.client.command("enable")
            self.client.command("unmute")
            try:
                self.check_routes()
                self.client.transport.connect()
                if control(self.mode_path) == "enabled":
                    self.client.audio.connect()
                    self.client.error = None
            except Exception as error:
                self.client.error = type(error).__name__
                self.client.audio.disconnect()
        self.client.step()
        current = (state.state.name, self.client.error)
        if current != self.previous:
            print(current[0], current[1] or "", flush=True)
            self.previous = current


def build_client(args):
    transport = RoomTransport(args.origin, args.room, read_token(args.credential))
    wake = OpenWakeWord.from_file(
        args.wake,
        melspectrogram=args.mel,
        embedding=args.embedding,
        threshold=args.wake_threshold,
    )
    vad = SileroVad.from_file(args.vad, threshold=args.vad_threshold)
    os.environ["ALSA_CONFIG_PATH"] = str(Path(__file__).with_name("alsa.conf").resolve())
    os.environ.pop("PIPEWIRE_NODE", None)
    os.environ["PIPEWIRE_ALSA"] = "{ node.dont-fallback = true }"
    device = "zalava_aec"
    audio = AudioLoop(
        SoundDeviceCapture(device),
        SoundDevicePlayer(device),
        wake,
        vad,
        silence_frames=args.silence_frames,
        min_speech_frames=args.min_speech_frames,
    )
    return LaptopClientLoop(audio, transport, enabled=lambda: control(args.control) == "enabled")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--room", required=True)
    for name in ("credential", "control", "wake", "mel", "embedding", "vad"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--wake-threshold", type=float, default=0.5)
    parser.add_argument("--vad-threshold", type=float, default=0.5)
    parser.add_argument("--silence-frames", type=int, default=5)
    parser.add_argument("--min-speech-frames", type=int, default=2)
    args = parser.parse_args()
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    client = None
    idle = None
    try:
        while running:
            if client is None:
                mode = control(args.control)
                if mode != "enabled":
                    if idle != mode:
                        print(mode.upper(), flush=True)
                        idle = mode
                    sleep(0.2)
                    continue
                client = build_client(args)
                endpoint = Endpoint(client, args.control)
            endpoint.step()
            if not client.audio.state.capturing:
                sleep(0.05)
    finally:
        if client is not None:
            client.close()
        print("DISABLED", flush=True)


if __name__ == "__main__":
    main()
