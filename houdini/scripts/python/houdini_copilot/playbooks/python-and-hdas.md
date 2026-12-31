---
title: Python scripting and digital assets (HDAs)
when: hou scripting, Python SOPs, tool scripts, building, versioning and installing digital assets, promoting parameters.
nodes: Object/geo, Sop/python, Sop/subnet, Sop/attribwrangle
---
## Workflow

Scripting with `hou`:

1. Get a container with `hou.node("/obj")` and call `createNode("geo")`, then create SOPs inside it. Wire with `setInput(index, node)`, set values with `parm("name").set(value)` or `setParms({...})`.
2. Force a cook with `cook(force=True)`. Read `errors()`, `warnings()` and `geometry()` on SOP nodes. Change time with `hou.setFrame`.
3. Shelf and tool scripts get a `kwargs` dictionary. Keep UI calls out of anything that must also run without a window.

Python SOP:

1. Create `python`. Code goes in its Python Code (python) parameter.
2. Read the geometry with `hou.pwd().geometry()` and edit it in place. Input 1 is copied in before the code runs.
3. Report problems with `raise hou.NodeError("message")`. For long loops call `hou.updateProgressAndCheckForInterrupt()`.
4. Prefer an `attribwrangle` for per-point math. Use Python for file reading, odd data and structure.

Digital assets:

1. Build the network inside a `subnet`, with relative references only, such as `ch("../sizex")`.
2. `subnet.createDigitalAsset(name="studio::mybox::1.0", hda_file_name=path, description="My Box", min_num_inputs=0, max_num_inputs=1)`.
3. Promote parameters: take `definition = node.type().definition()`, read `definition.parmTemplateGroup()`, `append` a template such as `hou.FloatParmTemplate`, then `definition.setParmTemplateGroup(group)`. Then point inner parameters at the new ones with `ch()` expressions. Read back the real parameter names first, since a vector named `size` gives `sizex`, `sizey`, `sizez`.
4. Persist with `definition.save(path)`.
5. New version: `definition.copyToHDAFile(path, new_name="studio::mybox::2.0")`. Old instances keep the old definition.
6. Install a library with `hou.hda.installFile(path)`.

## Settings that matter

- Internal name: `namespace::name::version`. It cannot be changed after creation. The version has digits and dots only.
- Minimum and maximum inputs, and the library file path. Do not leave the library in a temporary folder.
- Template defaults, minimum and maximum, so the asset opens in a sensible state.
- On an instance, `allowEditingOfContents()` unlocks it and `matchCurrentDefinition()` relocks it.

## Check the result

- `hou.hda.definitionsInFile(path)` lists the versions in the library.
- Create an instance by its full name, such as `createNode("studio::mybox::1.0")`. Check that the promoted parameters exist.
- Change a promoted parameter, cook, and compare the bounding box of the output. It must change.
- Check `errors()` and `warnings()` on the instance.
- For a Python SOP, compare the point count and bounds with the input.

## Avoid

- Absolute node paths inside an asset. They break outside the scene.
- Setting parameters from inside a Python SOP. It breaks dependencies.
- Looking up a versioned asset by its short name only. Use the full name.
- Editing a locked instance's contents.
- Python loops over every point when a wrangle would do.

## Learning a user's HDA
Read its parameters and help (get_node_info, get_node_card), open its example scene and note the values that differ from defaults, then save a short card (what each control does, the maker's settings) with My Tools or in the project notes. When the artist tunes sliders, read the changed values back and save them as the preset.
