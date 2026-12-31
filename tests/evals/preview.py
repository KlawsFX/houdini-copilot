"""Run with hython: render preview images of one eval scene.

    hython preview.py <scene.hip> <start> <end> <step>

Frames whatever is displayed and renders the frames through the OpenGL ROP,
which works without a window. Images are written next to the scene as
<scene>_f<frame>.jpg. The scene is never saved.

One scene and one render call per process on purpose: a second render call
in the same windowless Houdini crashes it (22.0.368).
"""

import math
import sys

import hou

RESOLUTION = (960, 540)
DIRECTION = hou.Vector3(1, 0.55, 1).normalized()


def displayed_box():
    box = None
    for obj in hou.node("/obj").children():
        try:
            if not obj.isDisplayFlagSet():
                continue
            node = obj.displayNode()
            geo = node.geometry() if node is not None else None
            if geo is None or geo.intrinsicValue("pointcount") == 0:
                continue
            if box is None:
                box = geo.boundingBox()
            else:
                box.enlargeToContain(geo.boundingBox())
        except Exception:
            pass
    return box


def main():
    scene = sys.argv[1].replace("\\", "/")
    start, end, step = (int(v) for v in sys.argv[2:5])
    hou.hipFile.load(scene, suppress_save_prompt=True, ignore_load_warnings=True)
    box = None
    for frame in range(start, end + 1, step):  # one camera, so motion reads as motion
        hou.setFrame(frame)
        here = displayed_box()
        if here is not None:
            if box is None:
                box = here
            else:
                box.enlargeToContain(here)
    if box is None:
        print("nothing is displayed")
        return
    distance = box.sizevec().length() * 2.4 + 0.5  # the whole diagonal fits a 16:9 frame
    camera = hou.node("/obj").createNode("cam", "eval_preview_cam")
    camera.parmTuple("t").set(box.center() + DIRECTION * distance)
    camera.parmTuple("r").set((-math.degrees(math.asin(DIRECTION[1])),
                               math.degrees(math.atan2(DIRECTION[0], DIRECTION[2])), 0))
    camera.parmTuple("res").set(RESOLUTION)
    camera.parm("near").set(distance * 0.01)
    camera.parm("far").set(distance * 100)
    rop = hou.node("/out").createNode("opengl", "eval_preview")
    rop.parm("camera").set(camera.path())
    rop.parm("picture").set(scene[:-4] + "_f$F3.jpg")
    rop.render(frame_range=(start, end, step))


if __name__ == "__main__":
    main()
