---
title: Solaris and Karma basics
level: beginner
summary: Build a USD stage, light it, give it materials and render a frame with Karma.
nodes: Lop/sopimport, Lop/merge, Lop/camera, Lop/domelight, Lop/distantlight, Lop/materiallibrary, Lop/assignmaterial, Lop/karmarendersettings, Lop/usdrender_rop, Vop/mtlxstandard_surface
---
## A stage with geometry
Goal: geometry from a SOP network appears in the Solaris scene graph.
Concepts: stage, scene graph tree, prim path, Lop/sopimport, USD, Scene Graph Tree pane
Done when: the stage contains at least one mesh prim that came from a SOP import.

## Organising the scene
Goal: a clean stage where several objects sit under clear names.
Concepts: Lop/merge, prim path, xform, layers, naming, scene graph hierarchy
Done when: the stage holds at least two mesh prims under tidy, descriptive paths.

## A camera
Goal: a camera that frames your objects and that you can look through.
Concepts: Lop/camera, focal length, look through, framing, resolution, aspect ratio
Done when: the stage has a camera prim and the objects sit inside its frame.

## Lights
Goal: a scene lit by a soft sky and one stronger directional light that casts clear shadows.
Concepts: Lop/domelight, Lop/distantlight, intensity, exposure, color temperature, shadow
Done when: the stage has at least one dome light and one distant light.

## Materials
Goal: two objects that look clearly different, for example painted metal and rough stone.
Concepts: Lop/materiallibrary, Vop/mtlxstandard_surface, base color, roughness, metalness, Lop/assignmaterial
Done when: at least two different materials exist and each is assigned to a different prim.

## Render a frame
Goal: a finished image on disk that matches what the viewport suggested.
Concepts: Lop/karmarendersettings, Lop/usdrender_rop, samples, resolution, output path, Karma CPU
Done when: a render ROP points to an output path and an image file exists there.

Exercise: Make a product shot. A single object on a simple ground gets a camera, a three-point light setup, a material with visible roughness, and a rendered image at a resolution of at least 1280 by 720.
