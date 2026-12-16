# Zalava room voice on Linux

This headless client waits for a local wake word, sends a bounded mono WAV to Zalava and plays the returned audio. It listens for a follow-up for five seconds after playback. It closes the microphone before upload and playback. The client keeps audio in memory. Review the retention policies of the speech providers separately.

When the host reports that recognition detected no speech, the client quietly returns to wake-word listening.

## Guided setup

Install the OS audio prerequisites listed below, then extract the released ZIP.
From the extracted directory, run:

```sh
python3 setup.py install --accept-model-license
```

This installs the client in `~/.local/share/zalava-voice`, creates its virtual
environment, downloads checksum-verified ONNX models, and installs the user
service. The included **Hey Jarvis** wake-word model is for noncommercial use;
review [the openWakeWord model license](https://github.com/dscripka/openWakeWord#license)
before accepting it. The installer will not overwrite an existing client. To
add this setup command to an existing installation of this same client version,
copy `setup.py` from the extracted archive into that client directory and run
it there; existing models, credentials and listening mode are preserved.

Create a room credential in Apps → Linux Voice over HTTPS. Pair without putting
it in shell history; the prompt hides what you type:

```sh
cd ~/.local/share/zalava-voice
python3 setup.py pair --origin https://localhost:8080 --room living-room --certificate ~/.config/zalava-development/voice-https/server.crt
python3 setup.py audio --restart
python3 setup.py start
python3 setup.py enable
```

The certificate argument above is for the local test setup. For an HTTPS server
whose certificate is already trusted by the system, omit `--certificate`;
for another Linux computer, use the actual trusted HTTPS origin and certificate
as applicable. `audio --restart` briefly interrupts audio; run `audio` without
the flag to install the configuration and restart the audio session later.
The room starts disabled unless an existing mode is already configured.

After credential rotation, run `pair` again and restart the service when
prompted. Use `python3 setup.py mute`, `enable`, `disable`, and `status` for
normal controls. `status` displays the service journal; no credential is shown.
Model downloads are pinned and checked before installation. Custom wake-word
models are not replaced; the installer stops if a file has different contents.

## Authority and host setup

Use a trusted HTTPS origin. The server must see a secure request. If terminating TLS at a proxy, accept forwarded transport headers only from the trusted proxy. Exclude authorization headers and request bodies from logs. Enable speech recognition with 16 kHz PCM WAV support and speech synthesis with a supported audio format. English is the default room language. For Spanish, set `agent.voice.room-language=es` on the host and select `es` in the recognition provider.

The device has no personal conversation, knowledge or approval rights. It can respond to “Hello” or “Hola” and configured phrases. Unmatched requests receive a refusal in the configured room language. There is no general chat fallback. Anyone within earshot can trigger an enabled command. A wake word does not identify a speaker.

The operator defines named commands in host configuration. The default set is empty. Review the provider, operation and exact arguments against the installed module before granting access. The examples below use illustrative identifiers. Use only a specific safe device action or a dedicated shared-list addition. Never map a command to a sensitive operation, a generic executor, a private resource or a field that accepts arbitrary targets. The host cannot infer safety from a third-party tool name.

```yaml
agent:
  voice:
    room-commands:
      lamp-on:
        kind: DEVICE
        phrase: turn on the living room light
        provider: example-device-provider
        operation: turn_on
        fixed:
          target: living_room_lamp
      add-item:
        kind: SHARED_LIST_ADD
        phrase: add to the shopping list
        provider: example-household-provider
        operation: add
        item-field: name
```

Device commands use fixed string arguments. List additions accept one trailing item of at most 96 code points. A command requires an active external provider with verified provenance and a unique side-effecting tool. The room grant binds to the installation and settings at issuance. Reissue it after reviewing changed configuration or artifacts. Removing a command from the running host configuration prevents use of that rule.

Use an authenticated administrator session over HTTPS with the normal CSRF token for both operations.

* POST `/api/voice/rooms/issue` with JSON `{"room":"living-room","revision":0,"commands":["lamp-on","add-item"]}`. Use an empty array for a greeting and refusal test. Save the returned token once in the private device credential file. Only a digest is stored on the host. A subsequent issue with the current revision rotates the token and replaces the complete command set.
* POST `/api/voice/rooms/revoke` with JSON `{"room":"living-room","revision":1}`, substituting the current revision. Revocation increments the revision and invalidates the credential. A stale revision yields a conflict. An action already dispatched can still complete.

The device uses only `GET /api/voice/room/status` and `POST /api/voice/room/turn` with `X-Zalava-Room` and the bearer token. It sends no cookies, follows no redirects and never retries a submitted action. Allow the response content length through the proxy. The status check runs on connection and each turn authenticates separately.

## Laptop installation

Use a dedicated user with access to the intended microphone and speakers. Install PipeWire, WirePlumber, the PipeWire ALSA and PulseAudio compatibility packages, the WebRTC AEC plugin, PortAudio, Python 3.14 and venv support. For unattended operation the user manager and audio permissions must persist without an interactive login.

Copy this directory to `~/.local/share/zalava-voice` and run the following there.

```sh
python3 -m venv venv
venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
venv/bin/python -m pip install --only-binary=:all: --no-deps openwakeword==0.6.0
venv/bin/python -B -m unittest discover
```

This is an ONNX-only installation. The pinned openWakeWord wheel declares a Linux TensorFlow Lite dependency without a Python 3.14 wheel. The second command deliberately skips its dependency resolver. The first command supplies the ONNX dependencies. Expect `pip check` to report the missing tflite-runtime. Do not select the TFLite backend.

Provide licensed local ONNX files under `models/`. Name the openWakeWord classifier `wake.onnx`, its two matching feature models `melspectrogram.onnx` and `embedding_model.onnx`, and the Silero v6.2.3 state-interface model `silero.onnx`. Model files and credentials are excluded from the distribution. Check model licenses independently of library licenses.

Copy `zalava-aec.conf` into `~/.config/pipewire/pipewire.conf.d/` and reload the user audio session when safe. Confirm the intended physical source and sink and inspect the graph for `zalava.source` and `zalava.sink`. The client uses its own ALSA configuration. Missing echo nodes prevent the initial connection. Node discovery alone does not establish real acoustic cancellation.

Create a private directory `~/.config/zalava-voice` with mode 0700. Write `ORIGIN=https://your-host` and `ROOM=living-room` on separate lines in `endpoint.env`. Store the bearer value alone in `token` with mode 0600. Keep it out of shell history. Install `zalava-voice.service` in `~/.config/systemd/user/`, reload the user service manager and enable the unit for unattended startup. Restart it after replacing a token.

## Wake sensitivity

The wake detector defaults to a score threshold of 0.5. If it often misses the
wake phrase, run `python3 setup.py diagnose --seconds 15` to measure intended
wakes and false activations in memory, then use `python3 setup.py sensitivity 0.2`
to save a tuned threshold and restart the user service. Values must be greater
than zero and at most one. An explicit `--wake-threshold` CLI flag overrides the
saved file for that invocation.
A lower threshold can increase unintended activations: any captured utterance is
sent to the configured recognition provider. Test both successful wakes and false
activations in the intended environment before leaving the client unattended.
Use `python3 setup.py sensitivity 0.5` and restart to restore the default.
The setting is kept separately from the room credential and survives pairing.

## Controls and checks

The mode file persists across restarts. A missing, invalid or unreadable mode disables capture. The following commands show each control separately.

```sh
printf '%s\n' enabled > ~/.config/zalava-voice/mode
printf '%s\n' muted > ~/.config/zalava-voice/mode
printf '%s\n' disabled > ~/.config/zalava-voice/mode
journalctl --user -u zalava-voice.service -f
```

`laptop.py` plays a subtle local wake chime in half-duplex mode (closing the microphone before the chime and keeping it closed during a short settle window) and waits briefly after assistant playback before reopening follow-up capture. Tune or disable these windows via `--post-playback-seconds` (default `0.45`), `--post-wake-seconds` (default `0.2`), `--wake-guard-frames` (default `0`), and `--no-wake-cue`.

To diagnose PipeWire routing and microphone levels strictly in memory (no audio saved to disk, no host/provider requests, no credentials read):

```sh
python3 setup.py diagnose --graph-only
python3 setup.py diagnose --seconds 15
```

If Bluetooth headsets are active as the default source/sink, PipeWire may link `zalava.capture` or `zalava.playback` to the headset instead of the laptop hardware. Check the `capture_inputs` and `playback_outputs` lines and, if needed, pin `target.object` in your local PipeWire echo-cancel config.

WAITING monitors the local wake detector. WAKING plays the local wake chime with capture closed. SETTLING keeps capture closed briefly after a chime or spoken reply so speaker tails do not self-trigger. LISTENING captures the command. PROCESSING and SPEAKING keep capture closed. FOLLOW_UP accepts another utterance without the wake word. MUTED and DISABLED suppress capture. DISCONNECTED retries the connection with a delay. A mute suppresses delayed playback but cannot undo a request already delivered to the host.

Before leaving the endpoint unattended, test the actual wake phrase, microphone range, speaker volume, echo suppression, mute across restart, denial of private requests and revocation. Check each permitted target separately. An accepted provider call does not prove a physical outcome.
