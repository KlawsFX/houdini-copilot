"""Which Claude model a turn runs on when the user leaves the choice to Auto.

A question about one parameter does not need the strongest model, and a
finished shot does not come out of the weakest. Auto sorts each request into
a tier from what the panel already knows (the mode, the words of the
request, attachments, how the last turn went) and runs it on that tier's
model. Nothing is sent anywhere to decide: the choice is local, instant and
free, and the same request always gets the same answer.

Inside one conversation the tier only moves when moving pays:
- up, when a request needs more or the last turn went wrong;
- down to the light model for a quick question or one small change, which
  costs less than even a cached read of the conversation on a bigger model;
- down one step or more only once the prompt cache has gone cold, because a
  warm cache makes the bigger model's reading of the history cheaper than a
  smaller model's first read of it.

No Qt and no Houdini in here.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

AUTO = "auto"

LIGHT, STANDARD, HEAVY, TOP = 0, 1, 2, 3
MODELS = ("haiku", "sonnet", "opus", "fable")      # by tier
LABELS = ("Haiku", "Sonnet", "Opus", "Fable")

# How long the service keeps a conversation's prompt cache warm: an hour on a
# Claude subscription, five minutes when billed per use with an API key.
CACHE_SECONDS = 3600
CACHE_SECONDS_API = 300

ASK, TEACH, BUILD = "ask", "teach", "build"       # policy's mode names

# Work that has a simulation, a look or a whole asset in it.
_SIM = (
    "pyro", "smoke", "fire", "flame", "explosion", "explode", "flip", "fluid",
    "water", "ocean", "splash", "pour", "rbd", "destruction", "destroy",
    "fracture", "shatter", "collapse", "crumble", "vellum", "cloth", "hair",
    "fur", "grain", "sand", "snow", "mpm", "crowd", "simulat", "whitewater",
)
_LOOK = (
    "realistic", "photoreal", "cinematic", "shot", "hero", "close-up",
    "closeup", "final", "production", "pristine", "senior", "render-ready",
    "portfolio", "believable", "lifelike", "like the photo", "like this photo",
    "match the reference", "match this", "look real", "looks real",
    "look natural", "looks like a",
)
# The user asking for less than a finished result.
_ROUGH = (
    "simple", "basic", "quick", "rough", "test", "stand-in", "standin",
    "placeholder", "blockout", "block out", "proxy", "low-res", "low res",
)
# A whole thing to make, where the model supplies the design.
_WHOLE = (
    "model a", "model an", "model the", "model me", "building", "house",
    "city", "street", "character", "creature", "vehicle", "car ", "ship",
    "environment", "landscape", "forest", "mountain", "interior",
    "procedural generator", "generator", "set dress", "set-dress",
    "light the", "lighting for", "lookdev", "look dev",
)
# Work with several parts that have to agree, even when it is spelled out.
_INVOLVED = (
    "digital asset", "hda", "operator name", "interface", "rig", "solver",
    "simulat", "constraint", "render", "material", "shader", "light",
    "camera", "looks", "look ", "natural", "natural-looking",
)
# A request to think something through rather than look something up.
_REASON = (
    "why", "review", "audit", "optimi", "compare", "plan ", "design",
    "strategy", "best way", "pipeline", "architecture", "debug", "diagnos",
    "what is wrong", "what's wrong", "not working", "explain how",
    "walk me through", "trade-off", "tradeoff",
)
# The user saying the last answer missed.
_COMPLAINT = (
    "still wrong", "still not", "still broken", "doesn't work", "does not work",
    "didn't work", "did not work", "not what i asked", "not what i wanted",
    "that's wrong", "that is wrong", "wrong again", "try again", "you broke",
    "worse", "undo that", "no, ", "nope",
)
# One small change to something that exists.
_SMALL_EDIT = re.compile(
    r"^\s*(please\s+)?(rename|set|change|turn|switch|move|rotate|scale|delete|"
    r"remove|connect|disconnect|wire|bypass|hide|show|select|colou?r|increase|"
    r"decrease|raise|lower|double|halve|"
    r"make\s+(it|the|this|that|them|these|those|all|every|each))\b", re.I)


@dataclass(frozen=True)
class Choice:
    tier: int
    model: str
    reason: str

    @property
    def label(self) -> str:
        return LABELS[self.tier]


def _hits(text: str, words) -> int:
    return sum(1 for word in words if word in text)


def _plain(text: str) -> str:
    return " " + " ".join((text or "").lower().split()) + " "


def small_edit(text: str) -> bool:
    """The request opens as one small change to something that exists
    ("rename ...", "set ...", "make it ...")."""
    return bool(_SMALL_EDIT.search(_plain(text).strip()))


def judged_by_eye(text: str) -> bool:
    """The request asks for a look (realistic, cinematic, a shot, ...)."""
    return bool(_hits(_plain(text), _LOOK))


def classify(mode: str, text: str, images: int = 0, files: int = 0) -> tuple[int, str]:
    """The tier a request needs, judged on its own, and why.

    The golden tasks set the lines (tests/run_evals.py): the standard model
    passes work that is spelled out, in any area of Houdini, and misses work
    that is judged by eye or left open, so that is what moves a request up.
    """
    plain = " " + " ".join((text or "").lower().split()) + " "
    length = len(plain.strip())
    sim, look, whole = _hits(plain, _SIM), _hits(plain, _LOOK), _hits(plain, _WHOLE)
    reason = _hits(plain, _REASON)
    steps = len(re.findall(r"\b(then|after that|and also|also|next|finally)\b",
                           plain)) + plain.count(";")
    # A request that gives its own numbers is a specification: less to judge.
    spelled_out = len(re.findall(r"(?<![\w/.])\d+(?:\.\d+)?", plain)) >= 3

    if mode in (ASK, TEACH):
        # Read-only: nothing is built, so the ceiling is one step lower.
        if images or files:
            return STANDARD, "it reads an attachment"
        if (reason and length > 240) or length > 700:
            return HEAVY, "a question that needs working through"
        if reason or length > 240 or (sim + look + whole and length > 120):
            return STANDARD, "a question about how or why"
        if mode == TEACH and re.search(
                r"\b(check|is this right|did i|my (scene|node|network|setup|model))\b", plain):
            return STANDARD, "checking a learner's work"
        return LIGHT, "a quick question"

    # BUILD
    if _hits(plain, _ROUGH) and not look and not images:
        sim = whole = 0                  # asked for less than a finished result
    if look and (sim or whole) or (images and (sim or look or whole)):
        return TOP, "a finished result, judged by eye"
    if look or images:
        return HEAVY, "a result judged by its look"
    if sim and not spelled_out:
        return HEAVY, "a simulation left open"
    if whole and not spelled_out:
        return HEAVY, "a whole model or scene to design"
    if length > 600 and not spelled_out or steps >= 4:
        return HEAVY, "a long request with several steps"
    # The light model passes short work that leaves nothing to decide (the
    # golden tasks, tests/run_evals.py --model haiku); it misses assets with
    # their own interface and anything judged by eye.
    plain_job = steps <= 1 and not (sim or whole or _hits(plain, _INVOLVED))
    if plain_job and length <= 160 and _SMALL_EDIT.search(plain.strip()):
        return LIGHT, "one small change"
    if plain_job and spelled_out and length <= 420:
        return LIGHT, "short work that is spelled out"
    return STANDARD, "an ordinary build"


_UNAVAILABLE = re.compile(
    r"model.{0,80}(not (available|found|supported|allowed|exist)|does not exist|"
    r"no access|not have access|unavailable|invalid)|"
    r"(not (available|supported)|no access|not have access|unavailable|invalid)"
    r".{0,80}model|not_found_error.{0,80}model", re.I | re.S)


def unavailable(error: str) -> bool:
    """The turn failed because this account cannot use the model, not
    because the work went wrong: Auto then steps down, not up."""
    return bool(_UNAVAILABLE.search(error or ""))


def complained(text: str) -> bool:
    plain = " " + " ".join((text or "").lower().split()) + " "
    return any(word in plain for word in _COMPLAINT)


def pick(mode: str, text: str, images: int = 0, files: int = 0,
         state: dict | None = None, live: bool = False, api_key: bool = False,
         now: float | None = None, ceiling: int = TOP) -> Choice:
    """The model for this turn. `state` is what `after()` returned for the
    last turn of this conversation; `live`: the conversation continues."""
    wanted, why = classify(mode, text, images, files)
    state = state if (live and state) else None
    if state is None:
        tier = wanted
    else:
        last = int(state.get("tier", STANDARD))
        idle = (time.time() if now is None else now) - float(state.get("at") or 0.0)
        cold = idle > (CACHE_SECONDS_API if api_key else CACHE_SECONDS)
        if state.get("failed") or complained(text):
            tier, why = max(wanted, last + 1), "the last turn went wrong, so a stronger model"
        elif wanted >= last:
            tier = wanted
        elif wanted == LIGHT:
            tier = LIGHT                    # cheaper than a cached read above
        elif cold:
            tier = wanted                   # nothing cached to lose
        else:
            tier, why = last, "the same model as the last turn, while its cache is warm"
    tier = max(LIGHT, min(int(tier), int(ceiling), TOP))
    return Choice(tier, MODELS[tier], why)


def after(choice: Choice, ok: bool, tool_errors: int = 0, reverted: bool = False,
          now: float | None = None) -> dict:
    """What to remember of a finished turn for the next pick."""
    return {"tier": choice.tier, "at": time.time() if now is None else now,
            "failed": bool(reverted or not ok or tool_errors >= 4)}
