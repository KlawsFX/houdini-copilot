"""Playbooks: how to work in each area of Houdini.

Houdini is many programs in one. The assistant's tools reach all of it, but
knowing which nodes make up a FLIP tank or a set of render passes is a
different matter from having a `create_node` tool. A playbook is a short,
reviewed description of one area: the standard workflow, the nodes it is
built from, how to check the result, and the mistakes to avoid. The
assistant reads the one it needs through the `houdini_playbook` tool, so the
system prompt stays small.

Each playbook is a Markdown file in the `playbooks` folder next to this
module, with a small header:

    ---
    title: Pyro (smoke, fire, explosions)
    when: Smoke, fire, explosions and other gaseous simulations.
    nodes: Sop/pyrosolver, Sop/pyrosource, Sop/volumerasterizeattributes
    ---

`nodes` lists every node type the text relies on, as Category/name without
a version. tests/real_houdini.py checks that each one exists in the running
Houdini, so a playbook cannot quietly refer to a node that is not there.

Pure Python.
"""

from __future__ import annotations

import re
from pathlib import Path

FOLDER = Path(__file__).with_name("playbooks")
_HEADER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


def _parse(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    header = _HEADER.match(text)
    if header is None:
        return None
    fields = {}
    for line in header.group(1).splitlines():
        key, colon, value = line.partition(":")
        if colon:
            fields[key.strip().lower()] = value.strip()
    if not fields.get("title"):
        return None
    return {
        "slug": path.stem,
        "title": fields["title"],
        "when": fields.get("when", ""),
        "nodes": [n.strip() for n in fields.get("nodes", "").split(",") if n.strip()],
        "body": text[header.end():].strip(),
    }


def all_playbooks(folder: Path | None = None) -> list[dict]:
    found = [_parse(path) for path in sorted((folder or FOLDER).glob("*.md"))]
    return [book for book in found if book is not None]


def index(folder: Path | None = None) -> str:
    """One line per playbook: its slug and title. The longer `when` text
    stays out of the system prompt, which must fit on a Windows command
    line; the [playbooks] hint routes a request by it instead."""
    return "\n".join(f"- {book['slug']}: {book['title'] or book['when']}"
                     for book in all_playbooks(folder))


def get(topic: str, folder: Path | None = None) -> str:
    """The playbook for a topic, by slug or by words from its title. An
    unknown topic returns the list of what exists."""
    books = all_playbooks(folder)
    wanted = re.sub(r"[^a-z0-9]+", " ", str(topic).lower()).split()
    if not books:
        return "No playbooks are installed."
    if not wanted:
        return "Playbooks:\n" + index(folder)
    best, best_score = None, 0
    for book in books:
        slug_words = book["slug"].replace("-", " ").split()
        text = f"{book['slug']} {book['title']} {book['when']}".lower()
        score = sum(3 if w in slug_words else 1 for w in wanted if w in text)
        if " ".join(wanted) == " ".join(slug_words):
            score += 100
        if score > best_score:
            best, best_score = book, score
    if best is None:
        return (f"There is no playbook for '{topic}'. Playbooks:\n" + index(folder)
                + "\nFor anything else, use search_help.")
    return f"# {best['title']}\n\n{best['body']}"


# ---- Which playbooks a Build request clearly needs -------------------------
#
# Reading a playbook used to depend on the model choosing to call the tool,
# and it skipped them exactly where they decide the result (the golden tasks
# shot_set_dressing and shot_camera_lens failed on rules their playbook
# states). The panel and tests/run_evals.py add one short [playbooks] line to
# a Build message naming the topics its words clearly point at. Like
# routing.py: local, instant, free, and the same request always gets the
# same answer. Words that appear in many requests ("box", "render") are left
# out on purpose: no hint is better than a wrong one.

HINT_LIMIT = 3
_TRIGGERS = {
    "set-dressing": ("set dress", "set-dress", "dress the", "dress it", "meadow",
                     "forest floor", "scatter rocks", "scatter trees"),
    "cinematography": ("add a camera", "place a camera", "a camera that", "camera angle",
                       "lens", "focal length", "depth of field", "photographer",
                       "framing", "dolly", "crane shot"),
    "layering-fx": ("secondary element", "secondary detail", "embers", "look real",
                    "looks real", "dust and debris", "real scale", "real-world scale",
                    "upres"),
    "lighting-scenes": ("golden hour", "time of day", "sunset", "sunrise", "overcast",
                        "moonlight", "night scene", "light shafts", "god rays",
                        "studio lighting", "product shot"),
    "lighting": ("light the", "lighting setup", "light rig", "three-point", "three point",
                 "key light", "rim light", "fill light", "rect light", "area light",
                 "dome light", "hdri", "light linking"),
    "terrain": ("terrain", "heightfield", "height field", "landscape", "mountain",
                "erosion", "valley"),
    "pyro": ("pyro", "smoke", "fire", "flame", "explosion", "explode", "fireball"),
    # Not the bare words "water" (a water bottle) or "flip" (flip the
    # normals): only their fluid senses. FLIP in capitals counts (suggest).
    "flip": ("flip fluid", "flip sim", "flip simulation", "flip solver", "flip tank",
             "water sim", "water simulation", "of water", "liquid", "fluid", "ocean",
             "river", "waterfall", "splash", "pour", "whitewater"),
    "rbd": ("rbd", "rigid body", "rigid bodies", "shatter", "shattered", "fracture it",
            "fracture the", "destruction", "debris"),
    "vellum": ("vellum", "cloth", "hair", "soft body", "soft bodies", "balloon", "grains",
               "flag", "fabric", "curtain", "sail"),
    "particles": ("particle", "emits", "emitter"),
    "modeling-fracture-ready": ("ready to fracture", "fracture-ready", "fracture ready",
                                "will destroy", "destroy it", "be destroyed"),
    # "material" alone, once "material attribute" and the like are out (_SETTING_NAMES).
    "materials": ("material", "materialx", "standard surface", "standard-surface",
                  "shader", "lookdev", "look dev"),
    # How a surface came to look used, not the bare "rust" or "dirt" (a dirt
    # road is terrain).
    "materials-realism": ("worn", "weathered", "rusty", "rusted", "grime", "grimy", "grungy",
                          "scratched", "chipped paint", "peeling paint", "pbr",
                          "displacement map", "realistic material", "photoreal material",
                          "wear and tear"),
    "rendering-karma": ("karma", "render settings", "turntable"),
    "render-passes": ("aov", "render pass", "cryptomatte", "light group", "holdout"),
    "render-optimization": ("render time", "denoise", "denoising", "renders slow",
                            "too noisy"),
    "solaris-layout": ("solaris", "usd stage", "into the stage"),
    "export-import": ("export", "alembic", "fbx", "bgeo", "file cache", "filecache",
                      "usd file"),
    "copernicus": ("copernicus", "cop network", "(cop)", "checkerboard texture"),
    "pdg-tops": ("top network", "pdg", "wedge", "work item"),
    "python-and-hdas": ("digital asset", "hda", "python sop", "shelf tool"),
    "animation": ("keyframe", "animate", "animated", "kinefx", "skeleton", "motion clip",
                  "retarget", "mocap", "bvh", "ragdoll", "secondary motion",
                  "walk cycle", "foot slide", "feet slide", "jiggle"),
    "vex": ("vex", "wrangle"),
    # The modeling kinds count only in a request to model something (below):
    # "rock" in a set-dressing request is a source shape, not a model to make.
    "modeling-architecture": ("building", "house", "room", "roof", "stairs", "staircase",
                              "fence", "corridor", "facade", "storey"),
    "modeling-hard-surface": ("hard surface", "hard-surface", "bracket", "machine",
                              "furniture", "electronics", "bolt"),
    "modeling-organic": ("rock", "cliff", "creature", "organic", "boulder", "eroded"),
    "modeling-curves": ("bottle", "pipe", "cable", "vase", "hose", "lathe", "revolve"),
    # A big model of several sections, each its own network (the playbook's
    # "when:"), not any prop with many pieces. No "tank" (a flip tank), "rig"
    # (a KineFX rig) or "crane" (a camera crane).
    "modeling-by-parts": ("robot", "engine", "vehicle", "mech", "spaceship", "starship",
                          "aircraft", "airplane", "helicopter", "locomotive", "excavator",
                          "bulldozer", "by part", "section by section",
                          "parts file"),
    "modeling-finish": ("ready to texture", "clean it up", "clean up", "cleanup"),
}
_FORMS = ("modeling-architecture", "modeling-hard-surface", "modeling-organic",
          "modeling-curves", "modeling-by-parts")
_MODELING = re.compile(r"\bmodel(s|ed|ing|led|ling)?\b|\bsculpt", re.I)
# A question is answered, not built: no reading list for it. "Can you build
# ..." is a polite request, not a question, so that opening comes off first.
_QUESTION = re.compile(
    r"^(why|what|how|where|which|when|is|are|does|do|can|could|should)\b|\?$")
_POLITE = re.compile(
    r"^(can|could|would|will) you (please )?(?=(create|build|make|model|set up|add|"
    r"simulate|design|light|dress|scatter|render|give|generate|put|place|animate|"
    r"sculpt|texture|shade)\b)")
_SET_UP = re.compile(r"(please\s+)?set\s+up\b")   # a new setup, not a setting
_NEGATED = re.compile(r"(\bnot|n't|\bno|\bwithout)\s+$")
# Words that name a Houdini setting here, not a topic: "material attribute",
# "material type" (RBD), "the display flag" (not a cloth flag).
_SETTING_NAMES = re.compile(r"\bmaterials? (attribute|type|path|name)s?\b"
                            r"|\b(display|render|bypass|template|selectable) flags?\b")

# A finished shot (policy.SYSTEM_PROMPT, "A finished shot"): a request with a
# look word (routing.judged_by_eye) also gets the shot playbooks that fit it.
# Order, after the playbooks its own words name: cinematography when it asks
# for a shot or a camera, then its subject (an effect: layering-fx, a place:
# set-dressing), then lighting-scenes, which every shot needs but which is the
# least specific. A model to make is not a shot ("A finished model" covers it).
_SHOT_WORDS = re.compile(r"\b(shot|cinematic|camera)\b")
_EFFECTS = ("pyro", "flip", "rbd", "vellum", "particles")
_PLACES = re.compile(
    r"\b(forest|woods|road|street|alley|city|town|village|meadow|field|valley|"
    r"landscape|mountains?|desert|beach|shoreline|coast|jungle|garden|park|canyon|"
    r"cave|ruins|environment)\b")


def _hits(plain: str, phrases) -> int:
    count = 0
    for phrase in phrases:
        # Whole words, plural allowed: "flip" is not "flipped".
        pattern = r"(?<![a-z])" + re.escape(phrase) + r"(s|es)?(?![a-z])"
        for found in re.finditer(pattern, plain):
            # "Do not fracture it yourself" asks for the opposite.
            if not _NEGATED.search(plain[max(0, found.start() - 9):found.start()]):
                count += 1
                break
    return count


def suggest(text: str, already=(), folder: Path | None = None) -> list[str]:
    """Up to HINT_LIMIT playbook slugs a Build request clearly needs, best
    first, leaving out `already` (hinted earlier in the conversation)."""
    from . import routing
    request = " ".join((text or "").lower().split())
    polite = _POLITE.match(request)
    if polite:
        request = request[polite.end():].rstrip("?").strip()
    small = (len(request) <= 160 and routing.small_edit(request)
             and not _SET_UP.match(request))            # one change to what exists
    if len(request.split()) < 6 or small or _QUESTION.search(request):
        return []                   # small, obvious or a question
    modeling = bool(_MODELING.search(request))
    plain = " " + re.sub(r"\S*/\S*", " ", request) + " "   # /obj/terrain is a name
    plain = _SETTING_NAMES.sub(" ", plain)
    scored = []
    for order, (slug, phrases) in enumerate(_TRIGGERS.items()):
        if slug in _FORMS and not modeling:
            continue
        hits = _hits(plain, phrases)
        if slug == "flip" and re.search(r"\bFLIP\b", text or ""):
            hits += 1               # the solver's name, as users write it
        if hits:
            scored.append((-hits, order, slug))
    topics = [slug for _, _, slug in sorted(scored)]
    # Every model needs the rules in the base playbook: a model request that
    # names no kind gets it, after the topics it did name. The parts file is
    # a way of working, not a kind: a robot vacuum is hinted it and skips it.
    if modeling and not any(slug.startswith("modeling") and slug != "modeling-by-parts"
                            for slug in topics):
        topics.append("modeling")
    if routing.judged_by_eye(request) and not modeling:
        if _SHOT_WORDS.search(plain):
            topics.append("cinematography")
        if any(slug in _EFFECTS for slug in topics):
            topics.append("layering-fx")
        if _PLACES.search(plain):
            topics.append("set-dressing")
        topics.append("lighting-scenes")
    installed = {book["slug"] for book in all_playbooks(folder)}
    wanted = []
    for slug in topics:
        if slug in installed and slug not in already and slug not in wanted:
            wanted.append(slug)
    return wanted[:HINT_LIMIT]


# The words that ask for a ready-made setup (setup_effect): every group of a
# line has to be in the message.
_PICTURE = r"\b(pictures?|images?|photos?|plates?|frames?)\b|\.(png|jpe?g|exr|tiff?)\b"
_SETUPS = {
    "metal_title": (r"\b(title|logo|lettering|letters)\b",
                    r"\b(metal|gold(en)?|silver|chrome|steel|copper|polished|film|movie)\b"),
    "block_flip": (r"\b(pictures?|images?|photos?)\b|\.(png|jpe?g|exr|tiff?)\b",
                   r"\b(blocks?|pixels?|tiles?|cubes?|mosaic)\b",
                   r"\b(transition|turns?|into|flip|change)"),
    "dust_transition": (_PICTURE, r"\b(dust|grains?|sand|particles?|ash)\b",
                        r"\b(transition|turns?|into|out of|away|dissolves?|forms?)\b"),
    "glass_burst": (r"\bglass\b", r"\b(burst|shatter|break|smash|explod|crack|broken)"),
    "silk_drape": (r"\b(silk|satin|cloth|fabric|veil|drape|sheet|curtain)",
                   r"\b(over|onto|cover|drap|drop|fall)"),
    "water_floor": (r"(?s)^(?!.*\btank\b).*\b(water|splash|spill|puddle)",
                    r"\b(floor|ground|slabs?|tiles|pavement|street)\b|_floor\b",
                    r"\b(splash|pour|spill|drop|fall|spread|hit)"),
    "fire_quench": (r"\b(fire|flames?|campfire)\b",
                    r"\b(put out|puts out|extinguish|quench|douse|goes? out)|\bput\b.*\bout\b"),
    "light_trails": (r"\b(trails?|streaks?|ribbons?|streamlines)\b",
                     r"\b(light|glow\w*|wind|air|energy|neon)\b"),
    "shockwave_haze": (r"\b(shock ?waves?|heat (haze|distortion|shimmer))\b",),
    "finish": (_PICTURE + r"|\b(shots?|film|render)\b",
               r"\b(grain|vignette|halation|film look|darker corners|colou?r grade|grade|"
               r"finish\w* (these|the|this|my))\b"),
    "measure_light": (r"\b(how (bright|much light)|light level|measure\w* (the )?light|"
                      r"brightness of the light)\b",),
    "steady": (r"\b(flicker\w*|boiling noise)\b", r"\b(frames?|render\w*|sequence|shot)\b"),
    "shot_list": (r"\bshot ?list\b|\block\b.*\b(shots?|frames)\b|\b(shots?|frames)\b.*\block",),
    "assemble": (r"\b(join|assemble|cut together|put together|edit)\b",
                 r"\b(shots?|frames|clips?|sequences?)\b",
                 r"\b(film|movie|video|sound|music|youtube|vimeo|linkedin)\b"),
}


def suggest_setups(text: str, already=()) -> list[str]:
    """The ready-made setups a message asks for, each once a conversation: a
    later "make it burst faster" is about the one that is there."""
    text = text.lower()
    return [name for name, groups in _SETUPS.items()
            if f"setup:{name}" not in already
            and all(re.search(group, text) for group in groups)]


def _setups_line(fits: list[str]) -> str:
    return (f"[setups] Ready-made for this: {', '.join(fits)}. If it is what the user "
            "means, build it first with setup_effect (through use_tool; no arguments "
            "lists the options) and give it the user's own objects and files. Then "
            "change its nodes to suit; by hand only what it does not cover.")


def hint_block(mode: str, text: str, already=(),
               folder: Path | None = None) -> tuple[str, list[str]]:
    """The [setups] and [playbooks] lines for a message, and what they name
    ("setup:glass_burst", "rbd"). Empty outside Build and when nothing clearly
    applies."""
    from . import routing
    if mode != routing.BUILD:
        return "", []
    topics = suggest(text, already, folder)
    fits = suggest_setups(text, already)
    lines = [_setups_line(fits)] if fits else []
    if topics:
        lines.append(f"[playbooks] {', '.join(topics)}: read these with houdini_playbook "
                     "before you plan or build.")
    return "\n".join(lines), [f"setup:{name}" for name in fits] + topics
