"""AI-generated 3D models: start a job with Meshy, Tripo, Hyper3D Rodin or
Hunyuan3D, and bring the finished GLB into /obj as an editable network.

generate_3d submits and returns a task id at once (a job takes minutes; the
main thread is not held). generate_3d_status checks it and, when the job is
done, downloads the GLB, unpacks its textures, and builds

    /obj/<name>   geo
        import     glTF SOP, flattened, material from the baked shader
        materials  matnet holding the shaders baked from the glTF materials
        normalise  Transform: scale to target height, base centred on the
                   origin, resting on the ground (Y up, metres)
        pack       Pack SOP, display node

Spending money needs confirm_spend=True; without it the call only states
what the provider charges. Keys come from the environment (model3d_providers).
"""

from __future__ import annotations

# Built-in
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import glb_tools, model3d_providers as providers
from houdini_copilot_bridge.dispatcher import register_handler

SIZE_RANGE = (0.02, 60.0)     # metres: outside this the model's scale is probably not metres
CLIENT = None                 # tests set a client; None is the real one


###### State

def _work_dir() -> Path:
    base = os.environ.get("HOUDINI_COPILOT_HOME") or str(Path.home() / ".houdini_copilot")
    path = Path(base) / "model3d"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _jobs_path() -> Path:
    return _work_dir() / "jobs.json"


def _load_jobs() -> dict:
    try:
        data = json.loads(_jobs_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_jobs(jobs: dict) -> None:
    tmp = _jobs_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(jobs, indent=1), encoding="utf-8")
    os.replace(tmp, _jobs_path())


def _ledger(entry: dict) -> None:
    """One line per submitted job: what was spent where, for the user's own tally."""
    try:
        with open(_work_dir() / "spend.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def _slug(text: str, fallback: str = "ai_model") -> str:
    words = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")[:32].strip("_")
    return words if words and not words[0].isdigit() else (fallback if not words else "m_" + words)


def _client():
    return CLIENT


###### Start a job

def _generate(*, prompt: str = "", image_path: str = "", provider: str = "auto",
              target_height_m: float | None = None, node_name: str = "",
              confirm_spend: bool = False) -> dict[str, Any]:
    """Start a text or image to 3D job. Returns a task id; nothing is waited for."""
    prompt, image_path = (prompt or "").strip(), (image_path or "").strip()
    if not prompt and not image_path:
        raise hou.OperationFailed("Give a prompt, an image_path, or both.")
    if target_height_m is not None and not (0 < float(target_height_m) <= 1000):
        raise hou.OperationFailed("target_height_m must be above 0 metres.")
    try:
        chosen = providers.choose((provider or "auto").lower())
        client = providers.make(chosen, client=_client())
        if image_path and not Path(image_path).is_file():
            raise providers.ProviderError(f"Image not found: {image_path}")
    except providers.ProviderError as error:
        raise hou.OperationFailed(str(error)) from None
    label = providers.LABELS[chosen]
    cost = providers.COST[chosen]
    if not confirm_spend:
        return {"submitted": False, "needs_confirmation": True, "provider": chosen,
                "cost": cost,
                "message": (f"This sends the job to {label}, which bills your account: {cost}. "
                            "Prices change; check the provider's page. Nothing was sent. "
                            "Ask the user, and on a yes call again with confirm_spend=true."),
                "other_providers_with_keys": [p for p in providers.available() if p != chosen]}
    try:
        handle = client.submit(prompt, image_path)
    except providers.ProviderError as error:
        raise hou.OperationFailed(str(error)) from None
    task_id = f"{chosen}:{handle}"
    jobs = _load_jobs()
    jobs[task_id] = {"prompt": prompt, "image_path": image_path, "provider": chosen,
                     "target_height_m": target_height_m, "node_name": node_name,
                     "started": time.time(), "node": ""}
    _save_jobs(jobs)
    _ledger({"t": time.time(), "task": task_id, "provider": chosen, "cost_note": cost})
    return {"submitted": True, "task_id": task_id, "provider": chosen, "cost": cost,
            "message": (f"Sent to {label}. It takes a few minutes. Call generate_3d_status "
                        "with this task_id to check it; a finished job is imported then.")}


###### Check a job and import it

def _status(*, task_id: str) -> dict[str, Any]:
    """State of a job; a finished one is downloaded and imported once."""
    jobs = _load_jobs()
    job = jobs.get(task_id)
    if job is None:
        raise hou.OperationFailed(f"Unknown task_id {task_id}. Task ids come from generate_3d.")
    if job.get("node") and hou.node(job["node"]) is not None:
        return {"state": "done", "task_id": task_id, "imported": True, **job["report"]}
    try:
        client = providers.make(job["provider"], client=_client())
        found = client.status(task_id.split(":", 1)[1])
    except providers.ProviderError as error:
        raise hou.OperationFailed(str(error)) from None
    if found["state"] == "failed":
        return {"state": "failed", "task_id": task_id, "error": found["error"] or "The job failed.",
                "message": "The provider reports the job failed; failed jobs are normally not charged."}
    if found["state"] != "done":
        return {"state": found["state"], "task_id": task_id, "progress": found["progress"],
                "message": "Not finished. Check again in a minute."}
    if not found["model_url"]:
        raise hou.OperationFailed("The job finished but gave no GLB file.")
    glb = _fetch(task_id, found["model_url"])
    report = _import(glb, job)
    job["node"], job["report"] = report["node"], report
    jobs[task_id] = job
    _save_jobs(jobs)
    return {"state": "done", "task_id": task_id, "imported": True, **report}


def _fetch(task_id: str, url: str) -> Path:
    folder = _work_dir() / re.sub(r"[^A-Za-z0-9_-]+", "_", task_id)[:80]
    folder.mkdir(parents=True, exist_ok=True)
    glb = folder / "model.glb"
    try:
        (_client() or providers.CLIENT).download(url, glb)
    except providers.ProviderError as error:
        raise hou.OperationFailed(str(error)) from None
    return glb


def _models_dir(name: str, glb: Path) -> Path:
    """Beside the saved hip when there is one, so the hip and its textures travel together."""
    try:
        if not hou.hipFile.isNewFile():
            return Path(hou.hipFile.path()).parent / "ai_models" / name
    except Exception:
        pass
    return glb.parent / "unpacked"


def _unique(parent, name: str) -> str:
    taken = {child.name() for child in parent.children()}
    if name not in taken:
        return name
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


def _import(glb: Path, job: dict) -> dict:
    """GLB -> /obj/<name> network. All or nothing."""
    try:
        document, _ = glb_tools.read_glb(glb)
        name = _unique(hou.node("/obj"), _slug(job.get("node_name") or job.get("prompt")
                                                or Path(job.get("image_path") or "").stem))
        folder = _models_dir(name, glb)
        gltf = glb_tools.unpack_glb(glb, folder)
    except (ValueError, OSError) as error:
        raise hou.OperationFailed(f"The downloaded model could not be read: {error}") from None
    gltf_path = str(gltf.resolve()).replace("\\", "/")
    materials = document.get("materials") or []
    target = job.get("target_height_m")
    with hou.undos.group("Copilot: generate_3d import"):
        geo = hou.node("/obj").createNode("geo", name)
        try:
            return _build(geo, gltf_path, len(materials), target, job, glb)
        except BaseException:
            geo.destroy()
            raise


def _build(geo, gltf_path: str, material_count: int, target, job: dict, glb: Path) -> dict:
    for child in geo.children():
        child.destroy()                       # a new geo object holds a default file node
    matnet = geo.createNode("matnet", "materials")
    baked: list[str] = []
    for index in range(max(material_count, 0)):
        source = geo.createNode("gltf", "bake_source")
        try:
            source.parm("gltffile").set(gltf_path)
            source.parm("loadby").set(4)                    # Material
            source.parm("materialid").set(index)
            source.parm("importmaterialas").set(1)          # Principled Shader
            source.parm("bakedoutputmatnet").set(matnet.path())
            source.cook(force=True)
            before = {c.path() for c in matnet.children()}
            source.parm("bakematerial").pressButton()
            baked += sorted({c.path() for c in matnet.children()} - before)
        finally:
            source.destroy()
    imported = geo.createNode("gltf", "import")
    imported.parm("gltffile").set(gltf_path)
    imported.parm("importnodegeometryas").set(1)            # Flattened Geometry
    if baked:
        imported.parm("materialnode").set(baked[0])
    imported.cook(force=True)
    if imported.errors():
        raise hou.OperationFailed("glTF import failed: " + "; ".join(imported.errors()))
    box = imported.geometry().boundingBox()
    size = box.sizevec()
    if size[1] <= 1e-9:
        raise hou.OperationFailed("The model has no height; it cannot be stood on the ground.")
    scale = float(target) / size[1] if target else 1.0
    centre = box.center()
    shift = (-centre[0] * scale, -box.minvec()[1] * scale, -centre[2] * scale)
    xform = geo.createNode("xform", "normalise")
    xform.setInput(0, imported)
    xform.parm("scale").set(scale)
    xform.parmTuple("t").set(shift)
    xform.setComment("Scaled to target height, base centred on the origin, Y up, metres")
    xform.setGenericFlag(hou.nodeFlag.DisplayComment, True)
    pack = geo.createNode("pack", "pack")
    pack.setInput(0, xform)
    pack.parm("createpath").set(False)
    pack.parm("transfer_attributes").set("shop_materialpath")
    pack.setDisplayFlag(True)
    pack.setRenderFlag(True)
    pack.cook(force=True)
    if pack.errors():
        raise hou.OperationFailed("Pack failed: " + "; ".join(pack.errors()))
    geo.layoutChildren()
    out = pack.geometry().boundingBox()
    final = out.sizevec()
    notes = []
    if not target and not (SIZE_RANGE[0] <= size[1] <= SIZE_RANGE[1]):
        notes.append(f"The model is {size[1]:.3g} m tall as delivered, which is not a believable "
                     "size; set target_height_m.")
    if material_count > 1:
        notes.append(f"The model has {material_count} materials; all faces use the first "
                     "baked shader and carry the others as material_override values on the "
                     "import node's primitives.")
    if not material_count:
        notes.append("The file has no material, so it shows with the default shader.")
    return {"node": geo.path(), "pack_node": pack.path(), "gltf_file": gltf_path,
            "glb_file": str(glb), "materials": baked,
            "size_m": [round(final[0], 4), round(final[1], 4), round(final[2], 4)],
            "base_y": round(out.minvec()[1], 6),
            "scale_applied": round(scale, 6), "original_height_m": round(size[1], 4),
            "prims": len(pack.geometry().prims()), "notes": notes,
            "network": ["import", "materials", "normalise", "pack"]}


register_handler("model3d.generate", _generate)
register_handler("model3d.status", _status)
