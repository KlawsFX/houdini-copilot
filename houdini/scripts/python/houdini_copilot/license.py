"""Houdini licence limits: what this licence does not let the AI do.

An AI that exports FBX on Apprentice, saves a `.hip` on Indie or builds a DOP
network on Houdini Core gets a failure or a restricted result. This module
detects the licence (`detect`), turns it into a short list of concrete rules
(`limits`), words them for the AI (`summary`) and for the Settings dialog
(`report`).

Only facts stated on sidefx.com are encoded. Anything the pages did not state
is marked UNVERIFIED below and is NOT told to the AI: wrong limits are worse
than none. When the licence is unknown the AI is told nothing.

Pure standard library. `hou` is imported lazily and every call into it is
guarded: nothing here raises to the caller.
"""

from __future__ import annotations

import os
import sys

try:  # outside Houdini there is no hou module
    import hou  # type: ignore
except Exception:  # pragma: no cover - depends on the host
    hou = None

# --------------------------------------------------------------- tier facts
# Checked 2026-12-01 against SideFX's own pages (Houdini 22.0):
#   COMPARE  https://www.sidefx.com/products/compare/
#   APPRENT  https://www.sidefx.com/products/houdini-apprentice/
#   INDIE    https://www.sidefx.com/products/houdini-indie/
#   SYSTEM   https://www.sidefx.com/docs/houdini/licensing/system.html
#   HOMDOCS  https://www.sidefx.com/docs/houdini/hom/hou/isApprentice.html
# Edit the facts here; nothing else in the module needs to change.
#
# Verified, per tier (and where it is stated):
#   Core    commercial; no Pyro Solver, Flow Solver, MPM, OTiS muscles; other
#           solvers only as Geometry [SOP] level tools; particles = "Sparks";
#           "work with the DOP nodes directly then Houdini FX is required"
#           (COMPARE, solver grid and note below it).
#   FX      commercial, unrestricted: no limits to tell the AI.
#   Indie   .hiplc/.hdalc/.piclc file formats (COMPARE, APPRENT); limited
#           commercial use, under $100K USD a year or funding under $1M USD
#           (INDIE, APPRENT); cannot be used in the same pipeline as commercial
#           Houdini (INDIE); third-party renderers allowed (INDIE, COMPARE).
#   Educ.   .hipnc/.hdanc/.picnc (COMPARE, APPRENT); non-commercial, only for
#           learning and teaching (APPRENT, COMPARE); unlimited resolution, no
#           render watermark, third-party renderers allowed (COMPARE).
#   Apprent .hipnc/.hdanc/.usdnc/.picnc; render resolution up to 1920x1080;
#           render watermark except .picnc; .exr/.tif/.jpg are watermarked;
#           FBX, Alembic, glTF import only; no IFD; no third-party renderers;
#           PDG Local Only; no Houdini Engine, assets unusable with Engine;
#           non-commercial; not in the same pipeline as commercial or Indie
#           (COMPARE file-format and render tables, APPRENT).
#   ApprenticeHD: no page lists a separate "HD" edition any more; the API
#           enum still exists and hou.isApprentice() is True for both (HOMDOCS).
#           UNVERIFIED that its limits equal Apprentice; treated as Apprentice
#           because the only Apprentice row on the chart is 1920x1080.
#
# UNVERIFIED, deliberately NOT told to the AI:
#   - what happens when a commercial session loads a non-commercial file or
#     asset (no sidefx.com page states a downgrade rule; only "cannot be used
#     in the same pipeline" is stated, and that is encoded).
#   - what the Karma/Mantra "token" counts (Core 5/10, Indie 2, Education 10,
#     Apprentice 1) mean for how many renders may run at once.
#   - Indie, Education export/import format limits (the chart shows all
#     formats supported) and any PDG limit other than Apprentice "Local Only".
#   - Mantra / IFD restrictions beyond the table; GUI watermark ("Unobtrusive"
#     on Indie, Education and Apprentice) is cosmetic and not reported.
#   - how hou.applicationName() reads in the GUI for Core vs FX: only hython
#     could be run (no GUI), where it is "hython" for every licence.

TIERS: dict[str, dict] = {
    "Commercial": {
        "label": "Houdini", "hip": ".hip", "limits": [],
    },
    "Indie": {
        "label": "Houdini Indie", "hip": ".hiplc",
        "limits": [
            # COMPARE, INDIE
            "Save scenes as .hiplc, never .hip or .hipnc, and digital assets as .hdalc "
            "(Indie uses its own file formats).",
            # INDIE, APPRENT
            "Indie is for commercial work only below $100K USD a year of revenue or $1M USD "
            "of funding: do not suggest it for work beyond that.",
            # INDIE, APPRENT
            "Indie files cannot be used in the same pipeline as commercial Houdini: do not "
            "plan to hand .hiplc scenes or .hdalc assets to a commercial Houdini.",
        ],
    },
    "Education": {
        "label": "Houdini Education", "hip": ".hipnc",
        "limits": [
            # COMPARE, APPRENT
            "Save scenes as .hipnc, never .hip or .hiplc, and digital assets as .hdanc "
            "(Education uses non-commercial file formats).",
            # APPRENT, COMPARE
            "This licence is non-commercial, for learning and teaching only: do not set up "
            "paid or client work and tell the user if they ask for it.",
        ],
    },
    "Apprentice": {
        "label": "Houdini Apprentice", "hip": ".hipnc",
        "limits": [
            # COMPARE render table, APPRENT
            "Renders are limited to 1920x1080 and carry a watermark: do not set a higher "
            "resolution, and tell the user.",
            # COMPARE file-format table
            "Renders to .exr, .tif and .jpg are watermarked; only .picnc renders are not.",
            # COMPARE
            "Save scenes as .hipnc, never .hip or .hiplc, assets as .hdanc, USD as .usdnc "
            "and renders as .picnc.",
            # COMPARE (FBX, Alembic, glTF: Import only; IFD blank)
            "FBX, Alembic and glTF can be imported but not exported, and IFD is unavailable: "
            "do not build export setups for them, and tell the user to use Indie or "
            "Education for that.",
            # COMPARE (3rd Party Rendering: not available), APPRENT
            "Third-party renderers (RenderMan, Arnold, Redshift, V-Ray, 3Delight, Octane) "
            "are not available: render with Karma.",
            # COMPARE (PDG | Tasks: Local Only)
            "PDG/TOPs runs locally only: do not set up farm or remote schedulers.",
            # COMPARE (Houdini Engine: not available), APPRENT
            "Houdini Engine is not available and assets made here cannot be used with it.",
            # APPRENT, COMPARE
            "This licence is non-commercial, for personal projects only, and cannot be used "
            "in the same pipeline as commercial or Indie Houdini.",
        ],
    },
}
TIERS["ApprenticeHD"] = dict(TIERS["Apprentice"])  # UNVERIFIED equal; see header

# Houdini Core is commercial but has no DOP access. Source: COMPARE solver grid.
CORE_LIMITS: list[str] = [
    "Houdini Core has no DOP network access: do not build or edit DOP networks; "
    "simulate only with the Geometry (SOP) level tools (Pyro FX, Fluids, Rigid Bodies, "
    "Vellum, and so on).",
    "The Pyro Solver, Flow Solver, MPM and OTiS muscle solvers are not available in "
    "Core: tell the user that Houdini FX is required.",
    "Particles in Core are limited to the Sparks tool: do not build POP networks.",
]

CATEGORIES = ("Commercial", "Indie", "Education", "ApprenticeHD", "Apprentice")

_UNKNOWN = {"category": "Unknown", "product": "Unknown", "version": "",
            "hip_extension": ".hip"}


# ------------------------------------------------------------------ detect

def _name_of(value) -> str:
    """'Commercial' from hou.licenseCategoryType.Commercial or similar."""
    for attr in ("name",):
        n = getattr(value, attr, None)
        if callable(n):
            try:
                n = n()
            except Exception:
                n = None
        if isinstance(n, str) and n:
            return n.split(".")[-1]
    return str(value).split(".")[-1].strip()


def _product(hou_mod, category: str) -> str:
    """FX or Core. Non-commercial editions work like FX. For commercial,
    the application / executable name decides (houdinicore vs houdinifx);
    anything else (hython, houdini) cannot tell, so Unknown."""
    if category in ("Indie", "Education", "Apprentice", "ApprenticeHD"):
        return "FX"
    names = []
    try:
        names.append(str(hou_mod.applicationName()))
    except Exception:
        pass
    try:
        names.append(os.path.splitext(os.path.basename(sys.executable))[0])
    except Exception:
        pass
    for n in names:
        n = n.lower()
        if "core" in n:
            return "Core"
        if "fx" in n:
            return "FX"
    return "Unknown"


def detect(hou_module=None) -> dict:
    """Licence facts. `hou_module` is for tests. Never raises."""
    try:
        h = hou_module if hou_module is not None else hou
        if h is None:
            return dict(_UNKNOWN)
        category = "Unknown"
        try:
            name = _name_of(h.licenseCategory())
            if name in CATEGORIES:
                category = name
        except Exception:
            pass
        if category == "Unknown":
            try:
                if h.isApprentice():
                    category = "Apprentice"
            except Exception:
                pass
        version = ""
        try:
            v = h.applicationVersion()
            version = f"{int(v[0])}.{int(v[1])}"
        except Exception:
            pass
        if category == "Unknown":
            out = dict(_UNKNOWN)
            out["version"] = version
            return out
        return {
            "category": category,
            "product": _product(h, category),
            "version": version,
            "hip_extension": TIERS[category]["hip"],
        }
    except Exception:
        return dict(_UNKNOWN)


# ------------------------------------------------------------------ limits

def _info(info: dict | None) -> dict:
    try:
        return detect() if info is None else info
    except Exception:
        return dict(_UNKNOWN)


def limits(info: dict | None = None) -> list[str]:
    """Rules the AI must follow for this licence. Empty when unrestricted or
    unknown."""
    try:
        info = _info(info)
        category = info.get("category")
        tier = TIERS.get(category)
        if tier is None:
            return []
        out = list(tier["limits"])
        if category == "Commercial" and info.get("product") == "Core":
            out = list(CORE_LIMITS)
        return out
    except Exception:
        return []


def _title(info: dict) -> str:
    category = info.get("category")
    if category == "Commercial":
        base = "Houdini Core" if info.get("product") == "Core" else (
            "Houdini FX" if info.get("product") == "FX" else "Houdini")
    elif category in TIERS:
        base = TIERS[category]["label"]
    else:
        base = "Houdini"
    version = info.get("version") or ""
    return f"{base} {version}".strip()


def summary(info: dict | None = None) -> str:
    """Block for the AI; empty when there is nothing to tell."""
    try:
        info = _info(info)
        rules = limits(info)
        if not rules:
            return ""
        lines = ["[license]", _title(info)]
        lines += [f"- {r}" for r in rules]
        lines.append("[/license]")
        return "\n".join(lines)
    except Exception:
        return ""


def report(info: dict | None = None) -> str:
    """Plain sentences for a Settings dialog; never empty."""
    try:
        info = _info(info)
        if info.get("category") not in TIERS:
            return ("The Houdini licence could not be detected, so Copilot applies "
                    "no licence limits.")
        rules = limits(info)
        title = _title(info)
        if not rules:
            return f"{title}: no licence restrictions that Copilot needs to respect."
        return f"{title} licence. Copilot follows these limits: " + " ".join(rules)
    except Exception:
        return "The Houdini licence could not be detected, so Copilot applies no licence limits."
