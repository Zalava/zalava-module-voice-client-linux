#!/usr/bin/env python3
"""Opt-in, strictly in-memory PipeWire and microphone diagnostic tool.

Never saves raw audio to disk, never contacts the Zalava host, never reads
room credentials, and never modifies service or listening mode state.
"""

import argparse
from array import array
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from audio_loop import FRAME_BYTES
from capture import CaptureOverflowError, SoundDeviceCapture

SILENCE_DBFS = -96.0
CLIP_THRESHOLD = 32760
REQUIRED_ECHO_NODES = (("zalava.source", "Audio/Source"), ("zalava.sink", "Audio/Sink"))
TARGET_NODE_NAMES = {"zalava.capture", "zalava.source", "zalava.sink", "zalava.playback"}
DEFAULT_THRESHOLDS = (0.5, 0.3, 0.15, 0.05)


def _validate_range(value, *, minimum, maximum, name):
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _extract_metadata_name(value):
    if isinstance(value, dict):
        return value.get("name")
    if isinstance(value, str):
        return value
    return None


def inspect_pipewire_graph(entries):
    """Summarize default devices, Zalava echo-cancel nodes, and active links."""
    nodes_by_id = {}
    zalava_nodes = {}
    defaults = {}
    links = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_type = entry.get("type")
        info = entry.get("info") or {}
        props = info.get("props") or {}
        if entry_type == "PipeWire:Interface:Node":
            node_id = entry.get("id")
            name = props.get("node.name")
            if node_id is not None:
                nodes_by_id[node_id] = name or f"node-{node_id}"
            if name in TARGET_NODE_NAMES:
                zalava_nodes[name] = {
                    "id": node_id,
                    "media_class": props.get("media.class"),
                    "state": info.get("state"),
                    "rate": props.get("audio.rate"),
                    "channels": props.get("audio.channels"),
                }
        elif entry_type == "PipeWire:Interface:Metadata":
            meta_props = entry.get("props") or props
            if meta_props.get("metadata.name") == "default":
                for item in entry.get("metadata") or []:
                    key = item.get("key")
                    if key in {
                        "default.audio.source",
                        "default.audio.sink",
                        "default.configured.audio.source",
                        "default.configured.audio.sink",
                    }:
                        name = _extract_metadata_name(item.get("value"))
                        if name:
                            defaults[key] = name
        elif entry_type == "PipeWire:Interface:Link":
            links.append((
                info.get("output-node-id"),
                info.get("input-node-id"),
            ))

    zalava_ids = {meta["id"]: name for name, meta in zalava_nodes.items() if meta["id"] is not None}
    capture_inputs = sorted({
        nodes_by_id.get(out_id, f"node-{out_id}")
        for out_id, in_id in links
        if zalava_ids.get(in_id) == "zalava.capture" and out_id is not None
    })
    playback_outputs = sorted({
        nodes_by_id.get(in_id, f"node-{in_id}")
        for out_id, in_id in links
        if zalava_ids.get(out_id) == "zalava.playback" and in_id is not None
    })

    warnings = []
    present = {
        (name, meta.get("media_class"))
        for name, meta in zalava_nodes.items()
    }
    missing = [name for name, media_class in REQUIRED_ECHO_NODES if (name, media_class) not in present]
    if missing:
        warnings.append("Missing required PipeWire echo-cancel nodes: " + ", ".join(missing))

    active_defaults = [
        defaults.get("default.audio.source"),
        defaults.get("default.audio.sink"),
    ]
    bluetooth_refs = sorted({
        value
        for value in active_defaults + capture_inputs + playback_outputs
        if isinstance(value, str) and "bluez_" in value
    })
    if bluetooth_refs:
        warnings.append(
            "Bluetooth audio device active in defaults/links ("
            + ", ".join(bluetooth_refs)
            + "); confirm PipeWire routes zalava.capture/zalava.playback to the intended laptop hardware."
        )

    return {
        "defaults": defaults,
        "zalava_nodes": zalava_nodes,
        "capture_inputs": capture_inputs,
        "playback_outputs": playback_outputs,
        "warnings": warnings,
    }


def load_pipewire_graph(runner=None):
    """Run pw-dump with a short timeout and parse the graph summary."""
    run = subprocess.run if runner is None else runner
    result = run(["pw-dump"], capture_output=True, check=True, timeout=4)
    return inspect_pipewire_graph(json.loads(result.stdout))


def analyze_frame(pcm):
    """Compute RMS dBFS, peak amplitude, and clipping count from 16-bit LE PCM."""
    if not pcm or len(pcm) % 2 != 0:
        raise ValueError("expected non-empty 16-bit PCM bytes")
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    count = len(samples)
    peak = 0
    clipped = 0
    sum_sq = 0.0
    for sample in samples:
        mag = abs(sample)
        if mag > peak:
            peak = mag
        if mag >= CLIP_THRESHOLD:
            clipped += 1
        sum_sq += sample * sample
    rms = math.sqrt(sum_sq / count) / 32768.0
    rms_dbfs = SILENCE_DBFS if rms <= 0.0 else max(SILENCE_DBFS, 20.0 * math.log10(rms))
    return {
        "rms_dbfs": round(rms_dbfs, 2),
        "peak": peak,
        "clipped": clipped,
        "samples": count,
    }


def _score_wake(wake, pcm):
    if hasattr(wake, "score"):
        return float(wake.score(pcm))
    return 1.0 if wake.wake(pcm) else 0.0


def _score_vad(vad, pcm):
    if hasattr(vad, "probability"):
        return float(vad.probability(pcm))
    return 1.0 if vad.speech(pcm) else 0.0


def _summarize_window(start_s, end_s, records):
    total_samples = sum(item["samples"] for item in records)
    total_clipped = sum(item["clipped"] for item in records)
    rms_mean = sum(item["rms_dbfs"] for item in records) / len(records)
    return {
        "start_seconds": round(start_s, 2),
        "end_seconds": round(end_s, 2),
        "frames": len(records),
        "rms_dbfs_mean": round(rms_mean, 2),
        "clipped_percent": round((100.0 * total_clipped / total_samples) if total_samples else 0.0, 3),
        "wake_max_score": round(max(item["wake_score"] for item in records), 4),
        "vad_speech_frames": sum(1 for item in records if item["vad_speech"]),
    }


def run_capture_diagnostic(
    capture,
    wake,
    vad,
    *,
    seconds=15.0,
    clock=monotonic,
    thresholds=DEFAULT_THRESHOLDS,
    window_seconds=5.0,
    max_consecutive_overflows=5,
):
    """Capture frames strictly in memory and return acoustic/model score metrics."""
    _validate_range(seconds, minimum=1.0, maximum=300.0, name="seconds")
    _validate_range(window_seconds, minimum=1.0, maximum=300.0, name="window_seconds")
    records = []
    overflows = 0
    consecutive_overflows = 0
    start = clock()
    capture.open()
    try:
        while clock() - start < seconds:
            try:
                pcm = capture.read()
            except CaptureOverflowError:
                overflows += 1
                consecutive_overflows += 1
                if consecutive_overflows > max_consecutive_overflows:
                    raise RuntimeError("too many consecutive microphone overflows during diagnostic")
                capture.open()
                continue
            consecutive_overflows = 0
            if len(pcm) != FRAME_BYTES:
                raise ValueError("unexpected PCM frame length")
            offset = max(0.0, clock() - start)
            metrics = analyze_frame(pcm)
            wake_score = _score_wake(wake, pcm)
            vad_prob = _score_vad(vad, pcm)
            vad_speech = vad_prob >= getattr(vad, "threshold", 0.5)
            records.append({
                "offset": offset,
                "rms_dbfs": metrics["rms_dbfs"],
                "peak": metrics["peak"],
                "clipped": metrics["clipped"],
                "samples": metrics["samples"],
                "wake_score": wake_score,
                "vad_prob": vad_prob,
                "vad_speech": vad_speech,
            })
    finally:
        capture.close()

    elapsed = max(0.0, clock() - start)
    threshold_hits = {
        str(t): sum(1 for item in records if item["wake_score"] >= t)
        for t in thresholds
    }
    if not records:
        return {
            "frames": 0,
            "elapsed_seconds": round(elapsed, 2),
            "overflows": overflows,
            "rms_dbfs_min": SILENCE_DBFS,
            "rms_dbfs_mean": SILENCE_DBFS,
            "rms_dbfs_max": SILENCE_DBFS,
            "peak_max": 0,
            "clipped_percent": 0.0,
            "wake_max_score": 0.0,
            "wake_threshold_hits": threshold_hits,
            "wake_top_peaks": [],
            "vad_max_prob": 0.0,
            "vad_speech_frames": 0,
            "windows": [],
        }

    total_samples = sum(item["samples"] for item in records)
    total_clipped = sum(item["clipped"] for item in records)
    rms_values = [item["rms_dbfs"] for item in records]
    top_peaks = [
        [round(item["offset"], 2), round(item["wake_score"], 4)]
        for item in sorted(records, key=lambda r: r["wake_score"], reverse=True)[:5]
    ]

    buckets = {}
    for item in records:
        index = int(item["offset"] // window_seconds)
        buckets.setdefault(index, []).append(item)
    windows = [
        _summarize_window(
            index * window_seconds,
            min(elapsed, (index + 1) * window_seconds),
            bucket,
        )
        for index, bucket in sorted(buckets.items())
    ]

    return {
        "frames": len(records),
        "elapsed_seconds": round(elapsed, 2),
        "overflows": overflows,
        "rms_dbfs_min": round(min(rms_values), 2),
        "rms_dbfs_mean": round(sum(rms_values) / len(rms_values), 2),
        "rms_dbfs_max": round(max(rms_values), 2),
        "peak_max": max(item["peak"] for item in records),
        "clipped_percent": round((100.0 * total_clipped / total_samples) if total_samples else 0.0, 3),
        "wake_max_score": round(max(item["wake_score"] for item in records), 4),
        "wake_threshold_hits": threshold_hits,
        "wake_top_peaks": top_peaks,
        "vad_max_prob": round(max(item["vad_prob"] for item in records), 4),
        "vad_speech_frames": sum(1 for item in records if item["vad_speech"]),
        "windows": windows,
    }


def format_report(report):
    """Format a concise, non-secret human-readable diagnostic report."""
    lines = ["PipeWire graph:"]
    graph = report.get("graph") or {}
    defaults = graph.get("defaults") or {}
    if defaults:
        for key in sorted(defaults):
            lines.append(f"  {key}: {defaults[key]}")
    else:
        lines.append("  defaults: (none reported)")
    nodes = graph.get("zalava_nodes") or {}
    for name in sorted(TARGET_NODE_NAMES):
        meta = nodes.get(name)
        if meta:
            lines.append(
                f"  {name}: id={meta.get('id')} state={meta.get('state')} "
                f"rate={meta.get('rate')} channels={meta.get('channels')}"
            )
        else:
            lines.append(f"  {name}: MISSING")
    lines.append("  capture_inputs: " + (", ".join(graph.get("capture_inputs") or []) or "(none)"))
    lines.append("  playback_outputs: " + (", ".join(graph.get("playback_outputs") or []) or "(none)"))
    for warning in graph.get("warnings") or []:
        lines.append(f"  WARNING: {warning}")

    capture = report.get("capture")
    if capture is not None:
        lines.append("")
        lines.append(
            f"In-memory capture ({capture['elapsed_seconds']}s, {capture['frames']} frames, "
            f"{capture['overflows']} overflows, no audio saved):"
        )
        lines.append(
            f"  RMS dBFS: min={capture['rms_dbfs_min']} mean={capture['rms_dbfs_mean']} "
            f"max={capture['rms_dbfs_max']} | peak={capture['peak_max']} | "
            f"clipped={capture['clipped_percent']}%"
        )
        hits = ", ".join(f">={k}: {v}" for k, v in capture["wake_threshold_hits"].items())
        lines.append(f"  Wake max score: {capture['wake_max_score']} ({hits})")
        if capture["wake_top_peaks"]:
            peaks = ", ".join(f"{score}@{offset}s" for offset, score in capture["wake_top_peaks"])
            lines.append(f"  Top wake peaks: {peaks}")
        lines.append(
            f"  VAD max prob: {capture['vad_max_prob']} | speech frames: {capture['vad_speech_frames']}"
        )
        for window in capture["windows"]:
            lines.append(
                f"  [{window['start_seconds']}s-{window['end_seconds']}s] "
                f"frames={window['frames']} rms={window['rms_dbfs_mean']} dBFS "
                f"clipped={window['clipped_percent']}% wake_max={window['wake_max_score']} "
                f"vad_frames={window['vad_speech_frames']}"
            )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=15.0)
    parser.add_argument("--graph-only", action="store_true")
    parser.add_argument("--device", default="zalava_aec")
    parser.add_argument("--wake", type=Path)
    parser.add_argument("--mel", type=Path)
    parser.add_argument("--embedding", type=Path)
    parser.add_argument("--vad", type=Path)
    parser.add_argument("--wake-threshold", type=float, default=0.5)
    parser.add_argument("--vad-threshold", type=float, default=0.5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        _validate_range(args.seconds, minimum=1.0, maximum=300.0, name="seconds")
        _validate_range(args.wake_threshold, minimum=1e-6, maximum=1.0, name="wake_threshold")
        _validate_range(args.vad_threshold, minimum=1e-6, maximum=1.0, name="vad_threshold")
        graph = load_pipewire_graph()
        report = {"graph": graph}
        if not args.graph_only:
            if not all((args.wake, args.mel, args.embedding, args.vad)):
                raise ValueError("--wake, --mel, --embedding, and --vad are required unless --graph-only is set")
            from models import OpenWakeWord, SileroVad

            if args.device == "zalava_aec":
                os.environ["ALSA_CONFIG_PATH"] = str(Path(__file__).with_name("alsa.conf").resolve())
                os.environ.pop("PIPEWIRE_NODE", None)
                os.environ["PIPEWIRE_ALSA"] = "{ node.dont-fallback = true }"
            wake = OpenWakeWord.from_file(
                args.wake,
                melspectrogram=args.mel,
                embedding=args.embedding,
                threshold=args.wake_threshold,
            )
            vad = SileroVad.from_file(args.vad, threshold=args.vad_threshold)
            capture = SoundDeviceCapture(args.device)
            report["capture"] = run_capture_diagnostic(capture, wake, vad, seconds=args.seconds)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Diagnostic failed: {error}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
