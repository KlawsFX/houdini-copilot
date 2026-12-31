"""Poly Haven (polyhaven.com, CC0): search its public catalogue and fetch the
files of one asset into a cache folder. No Houdini here, so it is unit
tested without it; the handler builds the nodes (polyhaven_handlers).

Only the three Poly Haven hosts are ever contacted, over https, with no key
and nothing about the user or the scene in a request. Files land in a
cache folder next to the hip file; a file already there with the right md5
is not fetched again.
"""

from __future__ import annotations

# Built-in
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

API = "https://api.polyhaven.com"
HOSTS = ("api.polyhaven.com", "dl.polyhaven.org", "cdn.polyhaven.com")
AGENT = {"User-Agent": "houdini-copilot/1.0 (polyhaven client)"}   # the API refuses a bare urllib agent
KINDS = {"hdri": "hdris", "hdris": "hdris", "texture": "textures", "textures": "textures",
         "model": "models", "models": "models"}
RESOLUTIONS = ("1k", "2k", "3k", "4k", "6k", "8k", "12k", "16k", "20k")
MAX_BYTES = 250 * 1024 * 1024      # the most one asset may download
BUDGET = 100.0                     # seconds of downloading; the bridge gives a command 120
TIMEOUT = 60.0
LISTING_TTL = 600.0                # seconds a catalogue listing is reused

_listings: dict[str, tuple[float, dict]] = {}

# Which file to take for each map, best first: (format, ...). Colour maps as
# 8 bit jpg (sRGB), data maps as float exr where Poly Haven has one.
MAP_FORMATS = {
    "Diffuse": ("jpg", "png"), "Rough": ("jpg", "png"), "Metal": ("jpg", "png"),
    "AO": ("jpg", "png"), "arm": ("jpg", "png"), "nor_gl": ("exr", "png", "jpg"),
    "Displacement": ("exr", "png", "jpg"),
}


class PolyHavenError(RuntimeError):
    """A request that failed, with a message to show."""


###### Requests

def _checked(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "") not in HOSTS:
        raise PolyHavenError(f"refused {url}: only https on {', '.join(HOSTS)} is contacted")
    return url


class _Same(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _checked(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    opener = urllib.request.build_opener(_Same)
    return opener.open(urllib.request.Request(_checked(url), headers=AGENT), timeout=TIMEOUT)


def get_json(path: str, **query) -> Any:
    url = API + path
    if query:
        url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v})
    try:
        with _open(url) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PolyHavenError(f"Poly Haven has no {path}") from exc
        raise PolyHavenError(f"Poly Haven answered {exc.code} for {path}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PolyHavenError(f"Poly Haven could not be reached: {exc}") from exc


###### Search

def kind_of(kind: str) -> str:
    found = KINDS.get(str(kind).strip().lower())
    if not found:
        raise PolyHavenError(f"kind must be hdris, textures or models, not {kind!r}")
    return found


def thumbnail(asset_id: str, info: dict) -> str:
    return info.get("thumbnail_url") or (
        f"https://cdn.polyhaven.com/asset_img/thumbs/{asset_id}.png?width=256&height=256")


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def score(asset_id: str, info: dict, words: list[str]) -> int:
    """How well an asset matches the words: id and name count most, then
    tags and categories, then the description. 0 is no match."""
    if not words:
        return 1
    name = " ".join(_words(asset_id) + _words(str(info.get("name", ""))))
    tags = " ".join(_words(" ".join(info.get("tags", []))) + _words(" ".join(info.get("categories", []))))
    text = " ".join(_words(str(info.get("description", ""))))
    total = 0
    for word in words:
        here = 4 * (word in name) + 2 * (word in tags) + (word in text)
        if not here:
            return 0           # every word must be found somewhere
        total += here
    return total


def search(kind: str, query: str = "", categories: str | list = "", limit: int = 10) -> dict:
    kind = kind_of(kind)
    cats = categories if isinstance(categories, str) else ",".join(categories or [])
    cats = ",".join(c.strip().lower() for c in cats.split(",") if c.strip())
    key = f"{kind}|{cats}"
    stamp, listing = _listings.get(key, (0.0, {}))
    if time.time() - stamp > LISTING_TTL:
        listing = get_json("/assets", t=kind, c=cats)
        _listings[key] = (time.time(), listing)
    words = _words(query)
    ranked = sorted(((score(i, a, words), a.get("download_count", 0), i) for i, a in listing.items()),
                    key=lambda row: (-row[0], -row[1], row[2]))
    limit = max(1, min(int(limit), 50))
    rows = []
    for points, _, asset_id in ranked:
        if points <= 0:
            break
        info = listing[asset_id]
        row = {"id": asset_id, "name": info.get("name", asset_id),
               "categories": info.get("categories", []), "tags": info.get("tags", [])[:12],
               "thumbnail": thumbnail(asset_id, info),
               "max_resolution": info.get("max_resolution"),
               "downloads": info.get("download_count")}
        dims = info.get("dimensions")
        if dims:                                   # millimetres in the catalogue
            row["size_m"] = [round(d / 1000.0, 3) for d in dims]
        rows.append(row)
        if len(rows) >= limit:
            break
    matched = sum(1 for p, _, _ in ranked if p > 0)
    return {"kind": kind, "query": query, "categories": cats, "matches": matched,
            "results": rows, "license": "CC0 (polyhaven.com)"}


###### Choosing files

def resolution_for(available, wanted: str) -> str:
    """The wanted resolution, or the nearest one below it, else the lowest."""
    def k(res: str) -> float:
        return float(res.rstrip("k"))
    options = sorted((r for r in available if re.fullmatch(r"\d+k", r)), key=k)
    if not options:
        raise PolyHavenError("the asset lists no resolutions")
    want = str(wanted).strip().lower()
    if want not in RESOLUTIONS:
        raise PolyHavenError(f"resolution must be one of {', '.join(RESOLUTIONS)}, not {wanted!r}")
    if want in options:
        return want
    below = [r for r in options if k(r) <= k(want)]
    return below[-1] if below else options[0]


def pick_format(entry: dict, order) -> tuple[str, dict] | None:
    for fmt in order:
        if fmt in entry:
            return fmt, entry[fmt]
    return None


def hdri_file(files: dict, wanted: str) -> dict:
    sets = files.get("hdri") or {}
    res = resolution_for(sets.keys(), wanted)
    got = pick_format(sets[res], ("hdr", "exr"))
    if got is None:
        raise PolyHavenError("this HDRI has no hdr or exr file")
    return {"resolution": res, "format": got[0], "files": [{"name": Path(got[1]["url"]).name, **got[1]}]}


def texture_files(files: dict, wanted: str) -> dict:
    """The maps of a texture at one resolution: {"maps": {map: file}}."""
    present = [m for m in MAP_FORMATS if m in files]
    if not present:
        raise PolyHavenError("this texture has none of the maps it is built from "
                             f"(it lists {', '.join(sorted(files))})")
    res = resolution_for(files[present[0]].keys(), wanted)
    maps: dict[str, dict] = {}
    for name in present:
        entry = files[name].get(res)
        got = pick_format(entry, MAP_FORMATS[name]) if entry else None
        if got:
            maps[name] = {"name": Path(got[1]["url"]).name, "format": got[0], **got[1]}
    return {"resolution": res, "maps": maps}


def model_files(files: dict, wanted: str) -> dict:
    """A model at one resolution: its USD (with textures) when offered, else
    its glTF. The listed "include" files keep their relative paths."""
    for fmt in ("usd", "gltf"):
        sets = files.get(fmt)
        if sets:
            res = resolution_for(sets.keys(), wanted)
            entry = sets[res][fmt]
            main = {"rel": Path(entry["url"]).name, **{k: entry[k] for k in ("url", "md5", "size")}}
            rest = [{"rel": rel, **{k: f[k] for k in ("url", "md5", "size")}}
                    for rel, f in (entry.get("include") or {}).items()]
            return {"resolution": res, "format": fmt, "main": main, "files": [main] + rest}
    raise PolyHavenError("this model offers neither USD nor glTF "
                         f"(it lists {', '.join(sorted(files))})")


###### Downloading

def cache_root(hip_saved: bool, hip_dir: str, home: str) -> Path:
    """$HIP/polyhaven when the hip is saved, else the Copilot folder."""
    return Path(hip_dir) / "polyhaven" if hip_saved else Path(home) / "polyhaven"


def _md5(path: Path) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(file: dict, target: Path, progress: Callable[[str], None] | None = None) -> bool:
    """Download one listed file to target unless it is already there with the
    right md5. True when it was downloaded."""
    if target.is_file() and file.get("md5") and _md5(target) == file["md5"]:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    digest = hashlib.md5()
    try:
        with _open(file["url"]) as reply, open(part, "wb") as out:
            for block in iter(lambda: reply.read(1 << 20), b""):
                out.write(block)
                digest.update(block)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        part.unlink(missing_ok=True)
        raise PolyHavenError(f"download of {file['url']} failed: {exc}") from exc
    if file.get("md5") and digest.hexdigest() != file["md5"]:
        part.unlink(missing_ok=True)
        raise PolyHavenError(f"{target.name} downloaded damaged (md5 differs); try again")
    os.replace(part, target)
    return True


def download(files: list[dict], folder: Path, key: str = "name") -> list[Path]:
    """Download every listed file into folder (the `key` entry is its path
    inside it). Refuses a download past MAX_BYTES, or a path leaving folder;
    stops after BUDGET seconds, keeping the files done, so a second call
    carries on."""
    started = time.time()
    total = sum(int(f.get("size") or 0) for f in files)
    if total > MAX_BYTES:
        raise PolyHavenError(f"{total // (1 << 20)} MB is more than the {MAX_BYTES // (1 << 20)} MB "
                             "one asset may download; ask for a lower resolution")
    root = folder.resolve()
    out = []
    for entry in files:
        target = (folder / entry[key]).resolve()
        if root != target and root not in target.parents:
            raise PolyHavenError(f"refused a file path outside the cache: {entry[key]}")
        if time.time() - started > BUDGET:
            raise PolyHavenError(f"stopped after {BUDGET:.0f} s with {len(out)} of {len(files)} files "
                                 "downloaded; call again to carry on, or ask for a lower resolution")
        fetch(entry, target)
        out.append(target)
    return out


def info(asset_id: str) -> dict:
    return get_json(f"/info/{urllib.parse.quote(asset_id, safe='')}")


def files(asset_id: str) -> dict:
    return get_json(f"/files/{urllib.parse.quote(asset_id, safe='')}")


def valid_id(asset_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,80}", str(asset_id or "")):
        raise PolyHavenError(f"{asset_id!r} is not a Poly Haven asset id (letters, digits, _ and -)")
    return asset_id
