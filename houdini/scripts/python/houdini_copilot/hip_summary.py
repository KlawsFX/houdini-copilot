"""Run with hython: print a text outline of a .hip file.

    hython hip_summary.py <file.hip>

Used to give the assistant another scene as reference without touching the
scene that is open. Output goes to stdout between BEGIN/END markers.
"""

import sys

LIMIT = 40000
MAX_PARMS = 14
MAX_VALUE = 400
MAX_CODE = 1800
CODE_PARMS = ("snippet", "python", "code", "vexsnippet", "script")


def describe(node, depth, out):
    kind = node.type().name()
    flags = []
    for label, getter in (("display", "isDisplayFlagSet"), ("render", "isRenderFlagSet"),
                          ("bypass", "isBypassed")):
        try:
            if getattr(node, getter)():
                flags.append(label)
        except Exception:
            pass
    inputs = [i.name() for i in node.inputs() if i is not None]
    line = "  " * depth + f"{node.name()} ({kind})"
    if inputs:
        line += " <- " + ", ".join(inputs)
    if flags:
        line += " [" + ", ".join(flags) + "]"
    out.append(line)
    shown = 0
    for parm in node.parms():
        try:
            if parm.isAtDefault() or parm.isHidden():
                continue
            try:
                value = "`" + parm.expression() + "`"
            except Exception:
                value = str(parm.eval())
        except Exception:
            continue
        cap = MAX_CODE if parm.name() in CODE_PARMS else MAX_VALUE
        if len(value) > cap:
            value = value[:cap] + "... (truncated)"
        pad = "  " * (depth + 2)
        out.append(pad + f"{parm.name()} = " + value.replace("\n", "\n" + pad + "  "))
        shown += 1
        if shown >= MAX_PARMS:
            out.append(pad + "...")
            break
    if node.isLockedHDA() if hasattr(node, "isLockedHDA") else False:
        return
    for child in node.children():
        describe(child, depth + 1, out)


def main():
    import hou

    path = sys.argv[1]
    try:
        hou.hipFile.load(path, suppress_save_prompt=True, ignore_load_warnings=True)
    except hou.LoadWarning:
        pass
    out = [f"Scene file: {path}",
           f"Frame range: {hou.playbar.frameRange()[0]:g}-{hou.playbar.frameRange()[1]:g} "
           f"at {hou.fps():g} fps", ""]
    for root in ("/obj", "/stage", "/mat", "/out", "/tasks", "/img", "/ch", "/shop"):
        node = hou.node(root)
        if node is None or not node.children():
            continue
        out.append(root)
        for child in node.children():
            describe(child, 1, out)
        out.append("")
    count = sum(len(hou.node(r).allSubChildren(recurse_in_locked_nodes=False))
                for r in ("/obj", "/stage", "/mat", "/out", "/tasks", "/img", "/ch", "/shop")
                if hou.node(r) is not None)
    out.insert(2, f"Nodes: {count}")
    text = "\n".join(out)
    if len(text) > LIMIT:
        text = text[:LIMIT] + "\n... (outline truncated)"
    sys.stdout.write("BEGIN_HIP_SUMMARY\n" + text + "\nEND_HIP_SUMMARY\n")


if __name__ == "__main__":
    main()
