"""Run with hython: dump scenes and HDAs to compact JSON, one file per input.

    hython dump_scene.py <chunk.json>

The chunk is a list of {sha, kind, path, out, hdas}. Nothing is ever saved
back. Progress goes to stdout as @@START / @@DONE / @@FAIL lines so the
caller can tell which file a crash or hang belongs to.
"""

import json
import os
import sys
import time
import traceback

import hou

DUMP_VERSION = 3    # 3: nodes list their file ("files") and node ("refs") parameters
MAX_NODES = 20000
MAX_PARMS = 60
MAX_VALUE = 300
MAX_CODE = 30000
CODE_NAMES = {"snippet", "python", "code", "vexsnippet", "script", "vex_code", "pythoncode"}
ROOTS = ("/obj", "/stage", "/mat", "/out", "/tasks", "/img", "/ch", "/shop", "/vex")
HDA_SECTIONS = ("PythonModule", "OnCreated", "OnLoaded", "OnUpdated", "OnInputChanged")
HDA_PARENTS = {
    "Sop": ("/obj", "geo"), "Object": ("/obj", None), "Dop": ("/obj", "dopnet"),
    "Driver": ("/out", None), "Lop": ("/stage", None), "Top": ("/obj", "topnet"),
    "Chop": ("/obj", "chopnet"), "Vop": ("/mat", None), "Cop2": ("/img", "img"),
    "Cop": ("/obj", "copnet"),
}
HFS = os.path.normcase(os.path.abspath(os.environ.get("HFS", ""))) + os.sep


def say(*parts):
    sys.__stdout__.write("@@" + " ".join(str(p) for p in parts) + "\n")
    sys.__stdout__.flush()


def norm(path):
    return os.path.normcase(os.path.abspath(path))


def raw(parm):
    try:
        return parm.rawValue()
    except Exception:
        try:
            return str(parm.eval())
        except Exception:
            return None


def is_code(tup, value):
    if tup.name() in CODE_NAMES or "\n" in value:
        return True
    try:
        return tup.parmTemplate().tags().get("editor") == "1"
    except Exception:
        return False


def reference_kind(tup):
    """"files" for a file-reference string parameter, "refs" for a node
    reference or a list of them, else None. The values stay in the dump (the
    local index uses them); scanshare.py never shares them."""
    try:
        template = tup.parmTemplate()
        if template.type() != hou.parmTemplateType.String:
            return None
        kind = template.stringType()
        if kind == hou.stringParmType.FileReference:
            return "files"
        if kind in (hou.stringParmType.NodeReference,
                    hou.stringParmType.NodeReferenceList):
            return "refs"
    except Exception:
        pass
    return None


def dump_parms(node, rec):
    parms, code = {}, {}
    files, refs = [], []
    try:
        tuples = node.parmTuples()
    except Exception:
        return
    for tup in tuples:
        try:
            if tup.isAtDefault():
                continue
            values = [raw(p) for p in tup]
        except Exception:
            continue
        values = [v for v in values if v is not None]
        if not values:
            continue
        kind = reference_kind(tup)
        if len(values) == 1 and is_code(tup, values[0]):
            code[tup.name()] = values[0][:MAX_CODE]
            if kind:
                (files if kind == "files" else refs).append(tup.name())
            continue
        if len(parms) >= MAX_PARMS:
            rec["more_parms"] = True
            continue
        values = [v[:MAX_VALUE] for v in values]
        parms[tup.name()] = values[0] if len(values) == 1 else values
        if kind:
            (files if kind == "files" else refs).append(tup.name())
    if parms:
        rec["parms"] = parms
    if code:
        rec["code"] = code
    if files:
        rec["files"] = files[:MAX_PARMS]
    if refs:
        rec["refs"] = refs[:MAX_PARMS]


def dump_node(node):
    rec = {"p": node.path(), "t": node.type().nameWithCategory()}
    try:
        ins = [[i, src.path()] for i, src in enumerate(node.inputs()) if src is not None]
    except Exception:
        ins = []
    if ins:
        rec["in"] = ins
    flags = ""
    for letter, getter in (("d", "isDisplayFlagSet"), ("r", "isRenderFlagSet"),
                           ("b", "isBypassed"), ("t", "isTemplateFlagSet")):
        fn = getattr(node, getter, None)
        try:
            if fn is not None and fn():
                flags += letter
        except Exception:
            pass
    if flags:
        rec["f"] = flags
    try:
        # An asset that does not ship with Houdini: a personal, studio or
        # course tool. What is inside it is never shared (scanshare.py).
        definition = node.type().definition()
        if definition is not None and not norm(definition.libraryFilePath()).startswith(HFS):
            rec["own"] = 1
    except Exception:
        pass
    try:
        comment = node.comment()
        if comment:
            rec["note"] = comment[:1000]
    except Exception:
        pass
    dump_parms(node, rec)
    return rec


def descend(node, own_libs):
    """Stock assets stay closed; course and embedded assets are opened."""
    try:
        definition = node.type().definition()
    except Exception:
        definition = None
    if definition is None:
        return True
    lib = definition.libraryFilePath()
    if lib == "Embedded":
        return True
    lib = norm(lib)
    if lib.startswith(HFS):
        return False
    try:
        locked = node.isLockedHDA()
    except Exception:
        locked = False
    return not locked or lib in own_libs


def walk(start, own_libs, notes):
    nodes, truncated = [], False
    stack = list(reversed(start))
    while stack:
        if len(nodes) >= MAX_NODES:
            truncated = True
            break
        node = stack.pop()
        nodes.append(dump_node(node))
        if not descend(node, own_libs):
            continue
        try:
            # Asset contents load lazily; unlocking (in memory only) forces them in.
            if node.isLockedHDA():
                node.allowEditingOfContents()
        except Exception:
            pass
        try:
            stack.extend(reversed(node.children()))
            for sticky in node.stickyNotes():
                text = sticky.text().strip()
                if text:
                    notes.append({"p": node.path(), "text": text[:2000]})
        except Exception:
            pass
    return nodes, truncated


def install(paths):
    done = []
    for path in paths or ():
        try:
            hou.hda.installFile(path)
            done.append(path)
        except Exception:
            pass
    return done


def uninstall(paths):
    for path in paths:
        try:
            hou.hda.uninstallFile(path)
        except Exception:
            pass


def base(entry):
    return {"sha": entry["sha"], "src": entry["src"], "kind": entry["kind"],
            "license": hou.licenseCategory().name(), "v": DUMP_VERSION}


def dump_scene(entry):
    hou.hipFile.clear(suppress_save_prompt=True)
    installed = install(entry.get("hdas"))
    data = {}
    try:
        try:
            hou.hipFile.load(entry["path"], suppress_save_prompt=True,
                             ignore_load_warnings=True)
        except hou.LoadWarning as exc:
            data["warn"] = str(exc)[:600]
        except hou.OperationFailed as exc:
            # Missing plugins or assets: the rest of the scene is still loaded.
            if not any(hou.node(r) is not None and hou.node(r).children() for r in ROOTS):
                raise
            data["warn"] = str(exc)[:600]
            data["partial"] = True
        data = dict(base(entry), **data)
        try:
            data["saved"] = hou.hscript("echo $_HIP_SAVEVERSION")[0].strip()
            data["fps"] = hou.fps()
            data["frange"] = list(hou.playbar.frameRange())
        except Exception:
            pass
        notes, start = [], []
        for root in ROOTS:
            node = hou.node(root)
            if node is None:
                continue
            start.extend(node.children())
            try:
                for sticky in node.stickyNotes():
                    if sticky.text().strip():
                        notes.append({"p": root, "text": sticky.text().strip()[:2000]})
            except Exception:
                pass
        own = {norm(p) for p in installed}
        data["nodes"], data["truncated"] = walk(start, own, notes)
        data["notes"] = notes
    finally:
        uninstall(installed)
    return data


def dump_hda(entry):
    hou.hipFile.clear(suppress_save_prompt=True)
    path = entry["path"]
    definitions = hou.hda.definitionsInFile(path)
    installed = install([path])
    data = dict(base(entry), assets=[], nodes=[], notes=[], truncated=False)
    try:
        for definition in definitions:
            node_type = definition.nodeType()
            category = node_type.category().name()
            asset = {"t": node_type.nameWithCategory(), "label": definition.description(),
                     "inputs": [node_type.minNumInputs(), node_type.maxNumInputs()]}
            try:
                templates = definition.parmTemplateGroup().entriesWithoutFolders()
                asset["parms"] = [[t.name(), t.label(), t.type().name()]
                                  for t in templates[:150]]
            except Exception:
                pass
            sections = {}
            for name in HDA_SECTIONS:
                try:
                    text = definition.sections()[name].contents()
                    if text.strip():
                        sections[name] = text[:MAX_CODE]
                except Exception:
                    pass
            if sections:
                asset["sections"] = sections
            data["assets"].append(asset)
            try:
                parent_path, container = HDA_PARENTS[category]
                parent = hou.node(parent_path)
                if container:
                    parent = parent.createNode(container)
                instance = parent.createNode(node_type.name())
                nodes, truncated = walk([instance], {norm(path)}, data["notes"])
                data["nodes"].extend(nodes)
                data["truncated"] = data["truncated"] or truncated
            except Exception as exc:
                asset["instance_error"] = str(exc)[:300]
    finally:
        uninstall(installed)
    return data


def main():
    with open(sys.argv[1], encoding="utf-8") as handle:
        chunk = json.load(handle)
    for entry in chunk:
        sha, out = entry["sha"], entry["out"]
        say("START", sha)
        started = time.time()
        try:
            data = dump_hda(entry) if entry["kind"] == "hda" else dump_scene(entry)
            with open(out + ".tmp", "w", encoding="utf-8", errors="replace") as handle:
                json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(out + ".tmp", out)
            say("DONE", sha, len(data["nodes"]), "%.1f" % (time.time() - started))
        except Exception:
            with open(out[:-5] + ".err", "w", encoding="utf-8") as handle:
                handle.write(traceback.format_exc()[-3000:])
            say("FAIL", sha)
    try:
        hou.hipFile.clear(suppress_save_prompt=True)
    except Exception:
        pass


if __name__ == "__main__":
    main()
