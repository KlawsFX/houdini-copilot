"""Putting a film together: frame sequences in shot order, a sound file, and
the delivery files, encoded by Houdini's own ffmpeg as a background job."""

from __future__ import annotations

import glob
import os
import re

# name: width, height, video rate options
PRESETS = {
    "youtube_4k": (3840, 2160, ["-rc", "vbr", "-cq", "17", "-b:v", "60M",
                                "-maxrate", "90M", "-bufsize", "180M"]),
    "vimeo_4k": (3840, 2160, ["-rc", "vbr", "-cq", "17", "-b:v", "60M",
                              "-maxrate", "90M", "-bufsize", "180M"]),
    "linkedin_1080p": (1920, 1080, ["-rc", "vbr", "-b:v", "18M", "-maxrate", "26M",
                                    "-bufsize", "52M"]),
}
# -1.4 dB before encoding: AAC overshoots a little, and the file must stay under -1 dB.
PEAK = 0.851


def frame_pattern(path: str) -> str:
    """name.$F4.exr, name.####.exr or name.%04d.exr as ffmpeg reads it."""
    path = re.sub(r"\$\{?F(\d?)\}?", lambda m: "%%0%sd" % m.group(1) if m.group(1) else "%d",
                  path)
    return re.sub(r"#+", lambda m: "%%0%dd" % len(m.group(0)), path)


def on_disk(pattern: str) -> list:
    """The numbers of the frames a %04d pattern finds on disk."""
    mark = re.search(r"%0?\d*d", pattern)
    if not mark:
        return []
    before, after = pattern[:mark.start()], pattern[mark.end():]
    names = (name.replace("\\", "/")[len(before):len(name) - len(after)]
             for name in glob.glob(glob.escape(before) + "*" + glob.escape(after)))
    return sorted(int(n) for n in names if n.isdigit() and os.path.isfile(pattern % int(n)))


def check_shots(shots: list) -> list:
    """[{frames, from, to}] with patterns ready, or a ValueError naming what is missing.
    Without from and to a shot is every frame on disk."""
    if not shots:
        raise ValueError('Give shots: [{"frames": ".../shot.$F4.exr", "from": 1, "to": 48}]')
    ready, missing = [], []
    for number, shot in enumerate(shots, 1):
        if not shot.get("frames"):
            raise ValueError(f'Shot {number} needs frames, such as ".../shot.$F4.exr".')
        pattern = frame_pattern(shot["frames"])
        found = on_disk(pattern) or [1]
        first, last = int(shot.get("from", found[0])), int(shot.get("to", found[-1]))
        if "%" not in pattern or last < first:
            raise ValueError(f"Shot {number}: frames needs a frame mark such as $F4, "
                             "and to must not be before from.")
        lost = [f for f in range(first, last + 1) if not os.path.isfile(pattern % f)]
        if lost:
            missing.append(f"shot {number}: {len(lost)} frames, first {pattern % lost[0]}")
        ready.append({"frames": pattern, "from": first, "to": last})
    if missing:
        raise ValueError("Frames are missing. " + "; ".join(missing))
    return ready


def command(ffmpeg: str, shots: list, output: str, preset: str, audio: str = "",
            fps: float = 24.0, encoder: str = "h264_nvenc", cues: list = ()) -> list:
    width, height, rate = PRESETS[preset]
    argv = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    graph = []
    for index, shot in enumerate(shots):
        if shot["frames"].lower().endswith(".exr"):
            argv += ["-apply_trc", "iec61966_2_1"]      # linear light to the screen
        argv += ["-framerate", "%g" % fps, "-start_number", str(shot["from"]),
                 "-i", shot["frames"]]
        graph.append(
            f"[{index}:v]trim=end_frame={shot['to'] - shot['from'] + 1},"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos"
            f":out_color_matrix=bt709:out_range=tv,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
            "setsar=1,format=yuv420p,setpts=PTS-STARTPTS,"
            f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709[v{index}]")
    graph.append("".join(f"[v{i}]" for i in range(len(shots))) +
                 f"concat=n={len(shots)}:v=1:a=0[v]")
    sounds = ([{"file": audio, "frame": 1, "gain": 0.0}] if audio else []) + list(cues)
    for number, sound in enumerate(sounds):
        argv += ["-i", sound["file"]]
        late = round((float(sound.get("frame", 1)) - 1) / fps * 1000)
        chain = f"[{len(shots) + number}:a]aresample=48000,aformat=channel_layouts=stereo"
        if late > 0:
            chain += f",adelay={late}:all=1"
        if sound.get("gain"):
            chain += f",volume={float(sound['gain']):g}dB"
        graph.append(chain + f"[s{number}]")
    if sounds:
        # Padded or cut to the picture's length: an endless pad with -shortest hangs.
        seconds = sum(shot["to"] - shot["from"] + 1 for shot in shots) / fps
        mix = "".join(f"[s{n}]" for n in range(len(sounds)))
        if len(sounds) > 1:
            mix += f"amix=inputs={len(sounds)}:normalize=0:duration=longest,"
        graph.append(mix + f"alimiter=limit={PEAK}:level=disabled,"
                     f"apad=whole_dur={seconds:.6f},atrim=end={seconds:.6f}[a]")
    argv += ["-filter_complex", ";".join(graph), "-map", "[v]"]
    if sounds:
        argv += ["-map", "[a]", "-c:a", "aac", "-b:a", "320k"]
    argv += ["-c:v", encoder]
    if encoder == "h264_nvenc":
        argv += ["-preset", "p7", "-tune", "hq", "-profile:v", "high"] + rate
    else:       # OpenH264 knows only a plain bit rate
        argv += ["-b:v", rate[rate.index("-b:v") + 1]]
    argv += ["-r", "%g" % fps, "-colorspace", "bt709", "-color_primaries", "bt709",
             "-color_trc", "bt709", "-movflags", "+faststart", output]
    return argv


def build(shots: list = (), audio: str = "", preset: str = "youtube_4k",
          fps: float = 24.0, output: str = "", encoder: str = "h264_nvenc",
          cues: list = (), run: bool = True) -> dict:
    import hou

    from houdini_copilot_bridge.handlers import job_handlers

    if preset not in PRESETS:
        raise ValueError(f"preset is one of: {', '.join(PRESETS)}")
    if encoder not in ("h264_nvenc", "libopenh264"):
        raise ValueError("encoder is h264_nvenc (NVIDIA cards) or libopenh264.")

    def expand(path: str) -> str:
        return job_handlers._expand(path).replace("\\", "/")

    shots = [{"frames": shot} if isinstance(shot, str) else shot for shot in shots or ()]
    shots = check_shots([dict(shot, frames=expand(shot.get("frames", ""))) for shot in shots])
    audio = expand(audio) if audio else ""
    cues = [dict(cue, file=expand(cue.get("file", ""))) for cue in cues or ()]
    for sound in ([audio] if audio else []) + [cue["file"] for cue in cues]:
        if not os.path.isfile(sound):
            raise ValueError(f"No sound file at {sound}")
    output = expand(output or f"$HIP/render/film_{preset}.mp4")
    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
    ffmpeg = os.path.join(hou.text.expandString("$HFS"), "bin",
                          "hffmpeg.exe" if os.name == "nt" else "hffmpeg").replace("\\", "/")
    argv = command(ffmpeg, shots, output, preset, audio, fps, encoder, cues)
    frames = sum(shot["to"] - shot["from"] + 1 for shot in shots)
    result = {"output": output, "shots": len(shots), "seconds": round(frames / fps, 2),
              "size": list(PRESETS[preset][:2]), "command": argv,
              "check": "watch the file, and listen for the peaks and the cue timing"}
    if run:
        result.update(job_handlers._start(command=argv, outputs=[output]))
    return result
