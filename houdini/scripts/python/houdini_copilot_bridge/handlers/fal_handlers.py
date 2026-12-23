"""Pictures and video from fal.ai, laid out by a Houdini camera.

generate_image: Nano Banana, text or text plus pictures. With a camera, the
shot is captured through it first and goes along as the layout, so the result
keeps the composition. generate_video: MiniMax H3 reference-to-video; a quick
layout flipbook through the camera is the motion reference.

Nothing is added to the scene. Files land in $HIP/generated (a temp folder
while the .hip is unsaved).

A fal job takes longer than a command may run (120 s on the main thread), so
each command does a short step and the tool in between asks again:

    fal.generate_image / fal.generate_video   capture, send, wait a little
    fal.collect                               wait a little more, save, record the cost

A reply with status "pending" carries everything `fal.collect` needs, so no
state is kept here. The picture sent to fal is the capture of the scene: it
leaves this machine, which the tool descriptions say.

All functions run on the main thread via the dispatcher.
"""

from __future__ import annotations

# Built-in
import os
import shutil
import subprocess
import tempfile
import time
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import fal_client
from houdini_copilot_bridge.dispatcher import register_handler

WAIT = 45.0               # seconds one command waits for fal before answering "pending"
HEADLESS_FRAMES = 6       # layout frames in a Houdini without a window (each is a child hython)
LAYOUT_SIZE = (960, 540)  # flipbook size with a window
MAX_REFERENCES = 13
SPEND_ENGINE = "fal"

# Overridable in tests: a function returning a Fal client.
client_factory = None


###### Helpers

def _fal() -> fal_client.Fal:
    if client_factory is not None:
        return client_factory()
    return fal_client.Fal(fal_client.resolve_key())


def _out_dir() -> str:
    """$HIP/generated, or a temp folder while the scene has no file."""
    if not hou.hipFile.isNewFile():
        folder = os.path.join(os.path.dirname(hou.hipFile.path()), "generated")
    else:
        folder = os.path.join(tempfile.gettempdir(), "houdini_copilot_generated")
    os.makedirs(folder, exist_ok=True)
    return folder


def _stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def _files(paths) -> list[str]:
    found = []
    for path in paths or []:
        path = os.path.expandvars(str(path))
        if not os.path.isfile(path):
            raise hou.OperationFailed(f"Reference file not found: {path}")
        found.append(path)
    return found


def _cam_check(camera: str) -> None:
    from houdini_copilot_bridge import headless_capture
    if not headless_capture._is_camera(camera):
        raise hou.OperationFailed(
            f"No camera at {camera}. Give a camera object's path (/obj/cam1), a camera "
            "LOP's path or a camera prim path.")


class _ThroughCamera:
    """Look through `camera` for captures, then put the viewport (or the
    headless camera choice) back as it was."""

    def __init__(self, camera: str):
        self.camera = camera

    def __enter__(self):
        from houdini_copilot_bridge import headless_capture
        from houdini_copilot_bridge.handlers import viewport_handlers
        _cam_check(self.camera)
        self.window = hou.isUIAvailable()
        if not self.window:
            self.before = headless_capture.chosen_camera
            headless_capture.chosen_camera = self.camera
            return self
        node = hou.node(self.camera)
        if node is None:
            raise hou.OperationFailed(
                "With a window the camera must be an /obj camera node (a stage "
                f"camera prim path cannot be set on the viewport): {self.camera}")
        self.viewport = viewport_handlers._find_scene_viewer().curViewport()
        self.before = self.viewport.camera()
        self.viewport.setCamera(node)
        return self

    def __exit__(self, *_):
        from houdini_copilot_bridge import headless_capture
        if not self.window:
            headless_capture.chosen_camera = self.before
        elif self.before is not None:
            self.viewport.setCamera(self.before)
        else:
            self.viewport.useDefaultCamera()


def _capture_frame(path: str) -> str:
    from houdini_copilot_bridge.handlers import viewport_handlers
    result = viewport_handlers.capture_screenshot(path)
    shot = result.get("output_path") or path
    if not os.path.isfile(shot):
        raise hou.OperationFailed("The capture through the camera made no picture.")
    return shot


def _size(path: str) -> tuple[int, int]:
    """Width and height of a picture: a PNG's header, else Pillow."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(24)
        if head[1:4] == b"PNG":
            return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
        from PIL import Image
        with Image.open(path) as image:
            return image.size
    except Exception:
        return 0, 0


def _encode(path: str) -> dict:
    """The still as the reply's image block (small JPEG)."""
    from houdini_copilot_bridge.handlers import viewport_handlers
    data, mime = viewport_handlers._downscale_and_encode(path)
    return {"image_base64": data, "mime_type": mime} if data else {}


def _record(endpoint: str, cost: float) -> None:
    try:
        from houdini_copilot import spend
        spend.record(SPEND_ENGINE, endpoint, 0, 0, cost)
    except Exception:
        pass


def _pending(job: dict, out: dict, note: str) -> dict:
    return {"success": True, "status": "pending", "job": job, "out": out, "note": note}


###### fal.generate_image

def generate_image(prompt: str, reference_paths=None, from_camera: str = "",
                   resolution: str = "1K", aspect_ratio: str = "",
                   wait: float = WAIT) -> dict:
    """Make a still. See the tool for the arguments."""
    if not str(prompt or "").strip():
        raise hou.OperationFailed("prompt is empty: say what the picture shows.")
    refs = _files(reference_paths)
    fal = _fal()
    folder, stamp = _out_dir(), _stamp()
    sent, layout = [], ""
    full = prompt.strip()
    if from_camera:
        with _ThroughCamera(from_camera):
            layout = _capture_frame(os.path.join(folder, f"layout_{stamp}.png"))
        sent.append(layout)
        full += (" The first reference image is a rough layout render from the "
                 "camera: keep its exact composition, camera angle, framing and the "
                 "placement of everything in it, and replace its flat shading with the "
                 "look described.")
    sent += refs
    if len(sent) > MAX_REFERENCES:
        raise hou.OperationFailed(f"At most {MAX_REFERENCES} reference pictures.")
    endpoint, res = fal_client.image_model(bool(sent), resolution)
    ratio = aspect_ratio or (
        fal_client.aspect_for(*_size(layout)) if layout else ("auto" if sent else "16:9"))
    body: dict[str, Any] = {"prompt": full, "num_images": 1, "output_format": "png",
                            "aspect_ratio": ratio}
    if endpoint.startswith("fal-ai/nano-banana-pro"):
        body["resolution"] = res
    if sent:
        body["image_urls"] = [fal.as_input(path) for path in sent]
    job = fal.submit(endpoint, body)
    cost = fal_client.image_cost(endpoint, res)
    out = {"kind": "image", "folder": folder, "name": f"generated_{stamp}",
           "cost_usd": cost, "layout_path": layout, "prompt": full, "model": endpoint}
    return _finish(fal, job, out, wait)


###### fal.generate_video

def _frames(start, end) -> list[float]:
    first, last = hou.playbar.playbackRange()
    first = float(first if start is None else start)
    last = float(last if end is None else end)
    if last < first:
        raise hou.OperationFailed(f"frame_range ends ({last:g}) before it starts ({first:g}).")
    return [first + i for i in range(int(last - first) + 1)]


def _layout_video(camera: str, frames: list[float], folder: str, stamp: str,
                  seconds: float) -> tuple[str, str]:
    """Flat layout frames through `camera`, encoded to an mp4 that lasts
    `seconds`. Returns (video path, first frame path)."""
    work = tempfile.mkdtemp(prefix="layout_", dir=folder)
    now = hou.frame()
    names = []
    try:
        with _ThroughCamera(camera) as through:
            if through.window:
                names = _flipbook(frames, work)
            else:
                step = max(1, -(-len(frames) // HEADLESS_FRAMES))
                for i, frame in enumerate(frames[::step]):
                    hou.setFrame(frame)
                    names.append(_capture_frame(os.path.join(work, f"f{i:04d}.png")))
    finally:
        hou.setFrame(now)
    if not names:
        raise hou.OperationFailed("The layout flipbook made no frames.")
    sequence = os.path.join(work, "seq%04d.png")
    for i, name in enumerate(names):
        os.replace(name, sequence % i)
    video = os.path.join(folder, f"layout_{stamp}.mp4")
    first = os.path.join(folder, f"layout_{stamp}.png")
    rate = len(names) / seconds
    ffmpeg = os.path.join(hou.text.expandString("$HFS"), "bin",
                          "hffmpeg.exe" if os.name == "nt" else "hffmpeg")
    done = subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-framerate", f"{rate:.5f}", "-i", sequence,
         "-vf", f"scale=trunc(iw/2)*2:trunc(ih/2)*2,tpad=stop_mode=clone:stop_duration={1 / rate:.4f},fps=24", "-c:v", "libopenh264",
         "-pix_fmt", "yuv420p", video],
        capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode != 0 or not os.path.isfile(video):
        raise hou.OperationFailed("Could not encode the layout video: " + done.stderr[-300:])
    shutil.copyfile(sequence % 0, first)
    shutil.rmtree(work, ignore_errors=True)
    return video, first


def _flipbook(frames: list[float], work: str) -> list[str]:
    """With a window: the viewer's flipbook, flat shaded, over the range."""
    from houdini_copilot_bridge.handlers import viewport_handlers
    viewer = viewport_handlers._find_scene_viewer()
    viewport = viewer.curViewport()
    settings = viewer.flipbookSettings().stash()
    settings.frameRange((frames[0], frames[-1]))
    settings.output(os.path.join(work, "fb.$F4.png").replace("\\", "/"))
    settings.useResolution(True)
    settings.resolution(LAYOUT_SIZE)
    display = viewport.settings().displaySet(hou.displaySetType.SceneObject)
    before = display.shadedMode()
    display.setShadedMode(hou.glShadingType.Flat)
    try:
        viewer.flipbook(viewport, settings)
    finally:
        display.setShadedMode(before)
    shots = sorted(n for n in os.listdir(work) if n.startswith("fb."))
    return [os.path.join(work, n) for n in shots]


def generate_video(prompt: str, camera: str, start=None, end=None,
                   resolution: str = "480p", style_image: str = "",
                   confirm: bool = False, wait: float = WAIT) -> dict:
    """Make a clip. Without confirm=True it only prices the job."""
    if not str(prompt or "").strip():
        raise hou.OperationFailed("prompt is empty: say what happens and how it looks.")
    if not camera:
        raise hou.OperationFailed("camera is required: the clip follows this camera's move.")
    res = fal_client.video_resolution(resolution)
    frames = _frames(start, end)
    layout_seconds = len(frames) / hou.fps()
    low, high = fal_client.REFERENCE_SECONDS
    if not low <= layout_seconds <= high:
        raise hou.OperationFailed(
            f"The frame range lasts {layout_seconds:.1f} s; the video model takes a "
            f"motion reference of {low} to {high} s. At {hou.fps():g} fps that is "
            f"{int(low * hou.fps())} to {int(high * hou.fps())} frames.")
    seconds = fal_client.video_seconds(layout_seconds)
    style = _files([style_image] if style_image else [])
    images = 1 + len(style)
    cost = fal_client.video_cost(res, seconds, images)
    estimate = {"estimate_usd": cost, "resolution": res, "seconds": seconds,
                "layout_seconds": round(layout_seconds, 2), "frames": len(frames),
                "model": fal_client.VIDEO,
                "basis": (f"{fal_client.VIDEO_PER_SECOND[res]:.2f} USD per second at {res} "
                          f"x {seconds} s; the first {fal_client.VIDEO_FREE_IMAGES} reference "
                          "pictures are free. An estimate from fal's listed prices.")}
    if not confirm:
        return {"success": True, "status": "needs_confirmation", **estimate,
                "note": f"Nothing was sent and nothing is spent. This would cost about "
                        f"${cost:.2f}. Call again with confirm=True to go ahead."}
    fal = _fal()
    folder, stamp = _out_dir(), _stamp()
    video, first = _layout_video(camera, frames, folder, stamp, layout_seconds)
    text = (prompt.strip() + " Follow the camera move and the layout of Video 1; "
            "Image 1 is its first frame, a rough flat layout render.")
    urls = [fal.as_input(first)]
    if style:
        text += " Match the look, light and colour of Image 2."
        urls.append(fal.as_input(style[0]))
    body = {"prompt": text, "duration": seconds, "resolution": res,
            "aspect_ratio": "adaptive", "reference_image_urls": urls,
            "reference_video_urls": [fal.upload(video)]}
    job = fal.submit(fal_client.VIDEO, body)
    out = {"kind": "video", "folder": folder, "name": f"generated_{stamp}",
           "cost_usd": cost, "layout_path": video, "layout_frame": first,
           "prompt": text, "model": fal_client.VIDEO, **{k: estimate[k] for k in ("seconds", "resolution")}}
    return _finish(fal, job, out, wait)


###### fal.collect

def _finish(fal: fal_client.Fal, job: dict, out: dict, wait: float) -> dict:
    result = fal.wait(job, wait)
    if result is None:
        return _pending(job, out, "fal is still working. Ask again with fal.collect.")
    return _save(fal, result, out)


def _save(fal: fal_client.Fal, result: dict, out: dict) -> dict:
    video = out["kind"] == "video"
    file = result.get("video") if video else (result.get("images") or [None])[0]
    if not isinstance(file, dict) or not file.get("url"):
        raise hou.OperationFailed(
            "fal finished but returned no " + ("video" if video else "image")
            + ": " + str(result.get("description") or result)[:300])
    ext = fal_client.extension(file.get("content_type", ""), file["url"],
                               ".mp4" if video else ".png")
    path = os.path.join(out["folder"], out["name"] + ext)
    fal.download(file["url"], path)
    _record(out["model"], out["cost_usd"])
    reply: dict[str, Any] = {
        "success": True, "status": "done", "path": path.replace("\\", "/"),
        "model": out["model"], "cost_usd_estimate": out["cost_usd"],
        "layout_path": (out.get("layout_path") or "").replace("\\", "/"),
        "prompt_sent": out["prompt"],
        "note": ("Saved under the scene's generated folder; nothing was added to the "
                 "scene. "
                 + ("" if video else "Pass this path as reference_path to check_reference "
                    "to measure its light and colour, or to generate_image as a reference.")),
    }
    if result.get("description"):
        reply["description"] = str(result["description"])[:400]
    if not video:
        reply.update(_encode(path))
    return reply


def collect(job: dict, out: dict, wait: float = WAIT) -> dict:
    """Wait a little more for a job that answered pending, then save it."""
    if not isinstance(job, dict) or not job.get("request_id") or not job.get("endpoint"):
        raise hou.OperationFailed("job is the `job` object of a pending reply.")
    if not isinstance(out, dict) or "folder" not in out:
        raise hou.OperationFailed("out is the `out` object of a pending reply.")
    if os.path.realpath(out["folder"]) != os.path.realpath(_out_dir())             or os.path.basename(out.get("name", "")) != out.get("name"):
        raise hou.OperationFailed("out does not belong to this scene's generated folder.")
    fal = _fal()
    return _finish(fal, job, out, wait)


###### Registration

register_handler("fal.generate_image", generate_image)
register_handler("fal.generate_video", generate_video)
register_handler("fal.collect", collect)
