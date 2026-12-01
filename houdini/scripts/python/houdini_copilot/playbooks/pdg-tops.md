---
title: PDG and TOPs (wedging, batch work, farms)
when: TOP networks: wedging parameters, batch processing files, per-frame caches and renders, dependency chains, schedulers.
nodes: Object/topnet, Top/wedge, Top/ropfetch, Top/ropgeometry, Top/usdrenderscene, Top/filepattern, Top/rangegenerate, Top/waitforall, Top/ffmpegencodevideo, Top/localscheduler, Top/inprocessscheduler, Top/hqueuescheduler, Top/deadlinescheduler, Top/tractorscheduler, Lop/usdrender_rop
---
## Workflow
1. Create a `topnet` (also available in `/stage`, SOPs and `/out`). It contains a `localscheduler`. Nodes generate work items, and wires define dependencies: an item waits only for the item it came from.
2. Variations: put a `wedge` before the render nodes. Set Wedge Count (`wedgecount`) and add entries to Wedge Attributes (`wedgeattributes`), each with an Attribute Name and a range, list or random choice. Items carry attributes such as `wedgenum` and `wedgeindex`.
3. Use values with `@name` references, for example `@wedgenum`; inside string parameters wrap them in backticks. A wedge can instead push a value into a chosen parameter with Target Parameter, so the scene needs no TOP expressions.
4. Run existing nodes: `ropfetch` with ROP Path (`roppath`) at a ROP such as `usdrender_rop` or a geometry ROP. Evaluate Using (`framegeneration`) picks single frame, range or the ROP's own range; All Frames in One Batch (`batchall`) cooks a range as one item. `ropgeometry` writes SOP caches with SOP Path (`soppath`) and Output File (`sopoutput`). `usdrenderscene` renders a LOP network or USD file with Karma: LOP Path (`loppath`), Render Settings Prim (`settings`).
5. Batch files: `filepattern` with Pattern (`pattern`) such as `$HIP/images/*.png` makes one item per file, with `@directory`, `@filename`, `@ext`. `rangegenerate` makes items from a numeric range (Value Range `range`).
6. Fan in: `waitforall` waits for all upstream items and merges them, for example before `ffmpegencodevideo` builds a video from frames.
7. Scheduler: `localscheduler` uses this machine, `inprocessscheduler` runs light items inside Houdini, `hqueuescheduler`, `deadlinescheduler` and `tractorscheduler` use a farm.
8. Cook: set the output flag on the last node and cook the output node; only upstream nodes run. Use Dirty and Cook to force a full recook.

## Settings that matter
- Local scheduler Total Slots (`maxprocsmenu`): limit them for heavy jobs so renders do not fight over one GPU or run out of memory.
- Cache Mode (`pdg_cachemode`) on ROP nodes: Automatic reuses valid outputs on disk, Write Files regenerates.

## Check the result
- Read the work item list per node: counts, states (cooked, failed, cancelled), output files.
- Check attributes on a few items, that output files exist, and that wedge outputs have distinct names.

## Avoid
- TOPs for one render or one cache. They pay off for many independent items (wedges, per-frame jobs, batch conversion) or a farm.
- A wedge placed after the render nodes, or output paths without `@wedgenum`: wedges overwrite each other.
- Expecting TOPs to notice changed or deleted output files. It does not. Dirty the node.
- The output flag on the wrong node: only upstream nodes cook.
- Many GPU renders at once on one card.
