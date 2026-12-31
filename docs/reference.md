# Reference: how Houdini Copilot works

For people who read, change or package the code. Using it is in the
[user guide](user-guide.md), installing it in [install](install.md), and the
text-to-motion page in [animate](animate.md).

- [How it works](#how-it-works)
- [Features, and where they live in the code](#features-and-where-they-live-in-the-code)
- [Your library](#your-library)
- [The hub: shared library, feedback, updates](#the-hub-shared-library-feedback-updates)
- [Settings](#settings)
- [Install by hand](#install-by-hand)
- [Tests](#tests)
- [Releasing](#releasing)

## How it works

```
Copilot panel (PySide, inside Houdini)
  -> Claude:    claude CLI, headless, Houdini tools only
     other AI:  tools/agent/agent.py, an OpenAI-compatible tool loop
     -> MCP server (tools/mcp, run with the .venv in this folder)
        -> Houdini bridge inside Houdini (houdini_copilot_bridge, hwebserver, port 8100)
```

The bridge runs Python, so it only answers Copilot's own processes on this
computer (`local_access.py`): it listens on 127.0.0.1 where the Houdini version
can be told to, and every call is refused unless it comes from this computer,
names this computer as the host, carries no `Origin` header (a web page always
sends one), has Copilot's own `X-Houdini-Copilot` header and carries the key of
this Houdini. The key is new at every start and lies in
`~/.houdini_copilot/bridge/<port>.key`, where other users of the computer cannot
read it; a program that runs as the same user can. A new client of the bridge
must send `local_access.client_headers(port)`, asked for again at each call.
Before it hands out the key that function lets the server prove that it knows the
key already (it signs a random number and its port), so a program that took the
port before Houdini started gets neither the key nor any command: without the key
in those headers, send nothing.

The AI is chosen in the panel's Settings (`providers.py`, saved to
`~/.houdini_copilot/ai.json`). Claude runs through the Claude CLI, with the
account sign-in or with an Anthropic API key. Every other AI runs through
`tools/agent/agent.py`: it connects to the same MCP servers, offers the model
only the tools the mode allows, runs the tool-call loop against the
service's `/chat/completions` endpoint and prints the same stream-json events
as the CLI, so the panel treats both alike. Services cap the number of
functions, so the agent shows the everyday tools directly and reaches the
specialist ones through `more_tools` / `use_tool`.

API keys are stored in `~/.houdini_copilot/keys.json`, encrypted with Windows
DPAPI for the current user, and are passed to the child process in its
environment, never on the command line. Keys already present in Houdini's
environment (`ANTHROPIC_API_KEY`) are deliberately not used: only the key
saved in Settings can be billed.

The Houdini bridge (`houdini_copilot_bridge`) and the MCP server (`tools/mcp`)
are bundled in this repo. They are derived from the MIT-licensed
[fxhoudinimcp](https://github.com/healkeiser/fxhoudinimcp) project; its notice is in
`LICENSES/fxhoudinimcp-MIT.txt`. This project adds the panel, the
Ask/Teach/Build tool policy, the build-verify-repair instructions and the
Teach hint ladder.

The assistant never opens, replaces or saves the `.hip` file. The scene
tools are denied, and `guard.py` enforces the same inside Houdini for the
general `execute_python` and `execute_hscript` tools: a call that arrives
through the bridge cannot clear, load or save the scene. Test rigs wrap their
own resets in `guard.trusted()`.

Build asks before large builds (`Ready to build?`, answered with the Build
it button). With *always ask* on in Settings, the planning turn gets the
read-only tool set, so that is enforced too.

The read-only guarantee of Ask and Teach is enforced in code, not by the
prompt: only the tools in `policy.READ_ONLY` are allowed and every other tool
is denied, by the CLI for Claude and by the agent for other AIs. In a chat
that has already had a Build turn, Ask and Teach keep the Build tool list
visible (`policy.disallowed_tools(mode, built=True)`): a list that shrinks
mid-conversation makes the model stop reading the scene. Those turns are
still read-only, because the CLI refuses any call outside the allowed list;
`tests/live_probe.py` forces such a call and checks the refusal.

## Features, and where they live in the code

- **Auto model choice.** The model menu starts on Auto (`routing.py`): each
  request runs on the smallest Claude model that does it well. A quick
  question, a small change or short work that spells out its numbers goes
  to Haiku, an ordinary build to Sonnet, an open build, a simulation or a
  model to design to Opus, a finished shot or hero asset to Fable. The
  lines were set from the golden tasks run on each model. The choice is
  made locally from the mode, the words of the request and its
  attachments; nothing is sent to decide. Inside a conversation it
  moves up when a request needs more or the last turn failed or was
  reverted, drops to Haiku for anything light, and otherwise stays put
  while the prompt cache is warm. The menu and the line under each reply
  name the model used. When the account does not have a model, Auto says
  so and stays below it from then on (picking Auto again retries them
  all). `tests/run_evals.py --model auto` runs the golden
  tasks the same way; picking a model by hand switches Auto off.
- **Exact model versions.** Each family in the model menu lists its versions
  (`runner.VERSIONS`), and "Other version…" takes any model name. The plain
  names (`opus`), which Auto uses too, run whatever version the installed
  Claude CLI maps them to. The line under each reply names the version that
  ran, as the CLI reported it.
- **Updates.** On launch the panel asks GitHub for the latest release of
  this repository (the hub is the fallback) and shows "Copilot X is out"
  with an **Update** button. One click downloads the Setup, checks its size
  and SHA-256 against the release, installs it silently and asks for a
  restart of Houdini. A git checkout, macOS and Linux open the release page
  instead. See [The hub](#the-hub-shared-library-feedback-updates).
- **Revert this build.** Every Build turn gets a checkpoint
  (`checkpoint.py`; `panel._revertible` holds the last 20 of a chat). The
  link under a turn undoes exactly what that turn did (Houdini's own undo
  stack); reverting an older build reverts the later ones first, after a
  confirmation. If the scene was edited afterwards, it only removes the
  nodes the turn created, and leaves any the user added to or replaced.
- **Assistant notes** (Settings > Edit notes). A Markdown file,
  `~/.houdini_copilot/notes.md`, read at the start of every new chat: your
  own assets, conventions and preferences. See `extras/notes.example.md`.
- **References** (Attach, drag and drop, paste an image or a link). Images,
  video (eight frames via ffmpeg), links (an image, a video file, a video
  site through `yt-dlp`, or a page's preview image and text), other `.hip`
  files (outlined by a separate hython, the open scene is not touched), PDFs
  and text files. Up to 8 per message. Build compares its result with the
  reference; Teach turns it into a plan with Next step / Help buttons
  (`teach.py` reads the plan back from the conversation).
- **History** (the clock button). Chats are saved to `~/.houdini_copilot/chats` and the
  most recent one from the last 24 hours reopens with the panel.
- **Actions.** Ready-made requests per mode: explain or tour a scene, an
  exercise, fix my scene, variations, save as HDA, light and render.
- **Usage.** Tokens per turn and per chat (cached tokens are not counted),
  and cost when an API key is billed: `spend.py` keeps a local ledger
  (`usage.jsonl`) priced with the per-1M-token prices the user enters in
  Settings; there are no built-in prices. `tools/agent` asks
  OpenAI-compatible services for usage and falls back when a server rejects
  the option.
- **Learning profile.** `profile.py` records which Teach steps were solved
  alone or with help, locally, and Teach pitches its hints with it.
- **Voice.** The microphone opens Windows voice typing in the message box.
- **Playbooks.** `playbooks/*.md` describe the workflow of each area of
  Houdini (modeling, VEX, Python and HDAs, pyro, FLIP, RBD, Vellum,
  particles, terrain, Solaris, lighting, materials, Copernicus, Karma,
  render optimisation, render passes, animation, export, PDG). The assistant
  reads them through the `houdini_playbook` tool, so the system prompt stays
  small. Each file lists the node types it relies on, and
  `tests/real_houdini.py` fails if one does not exist in the installed
  Houdini. `tests/evals/tasks_domains.json` holds a golden task per area.
- **A finished shot.** Four playbooks hold the craft a senior artist adds on
  top of a working setup: `layering-fx` (the stack of elements behind a real
  effect), `set-dressing` (layering assets into an environment),
  `lighting-scenes` (the lighting recipe per kind of scene) and
  `cinematography` (lens, camera height, depth of field, framing). The
  "A finished shot" section of the prompt has Build pick layers, light and
  lens on purpose and review each look capture against them; Teach uses the
  same playbooks, and four learning paths teach them (`layering-an-effect`,
  `set-dressing`, `lighting-a-scene`, `camera-and-lens`). The `shot_*` golden
  tasks score the habits themselves (lens and camera height for a huge
  subject, a low sun off the camera axis with thin fog, size classes and
  variants in a dressed ground, real dust and debris on a collapse);
  `run_evals.py` records which playbooks each run read.
- **A finished model.** Six playbooks hold the modeling craft per kind of
  form: `modeling-hard-surface`, `modeling-organic`, `modeling-curves`,
  `modeling-architecture`, `modeling-fracture-ready`, and `modeling-finish`
  (the quality gate every model passes). The read-only `check_model` tool
  (`houdini_copilot_bridge/model_check.py`) measures a model without touching
  the scene: open and non-manifold edges, degenerate polygons, duplicate
  points, winding, unbevelled hard edges, UVs, size and placement, with a
  list of `issues` worst first. The "A finished model" section of the prompt
  has Build run it until the list is empty; Teach checks a learner's model
  with it, and six learning paths teach the same craft. The `model_*`
  golden tasks score the result (closed, bevelled, real size, wall
  thickness, clean topology).
- **Materials that hold up close.** The `materials-realism` playbook holds
  measured base colours and IORs with their sources, wear and dirt from
  Karma's curvature and occlusion nodes and Copernicus grunge masks,
  displacement, and the UV chain with `uvrelax`. `get_usd_materials` reports
  each material's values, textures and `notes`
  (`houdini_copilot_bridge/material_check.py`: defaults never set, values
  outside the measured ranges, sRGB on data maps, missing files, displacement
  as bump, geometry without UVs), and `check_model` measures how evenly UVs
  spread a texture (`uv_density_spread`, `uv_stretched`, `uv_overlap`). Both
  report; neither decides.
- **Realism per area, measured.** Three read-only reports, found through
  `more_tools` and announced by their playbooks, state numbers and `notes`
  and decide nothing. `check_scatter` (`set-dressing`, `terrain`): density,
  evenness of spacing, size bands, variants in blocks, facing, lean, overlap,
  and copies that float or are buried. `check_sim` (`layering-fx`): size in
  metres, the time a thing that tall takes to fall its own height, how fast
  falling points fall against 9.81 m/s2, speed in voxels a frame, what each
  volume holds. `check_motion` (`animation`): eases, constant velocity, fall
  against gravity, landings, and how far a foot slides while it is down.
  The playbooks add erosion at more than one scale, real-scale FX and
  upres, and weight, contact and secondary motion
  (`houdini_copilot_bridge/scatter_stats.py`, `motion_stats.py`).
- **A shot's light and lens, measured.** `check_shot` (`lighting-scenes`,
  `cinematography`) reads every camera and every light that is on, in /obj or
  on the stage: the lens (with its full-frame equivalent), height above the
  ground, distance to the subject, how much of the frame it fills and whether
  the edge cuts it, and each light's angle off each camera's axis counted as
  the playbooks count it (0 from behind the camera, 180 facing it; a physical
  sky is read through its sun). `setup_look_rig` takes a `camera` the scene
  already has and lights for it; without one it says what the key is to each.
- **A reference photo, measured.** `check_reference` (`lighting`) reads an
  image file and, given a capture or render, a second one. It states
  luminance percentiles, the key in stops from 18% grey, contrast, clipped
  black and white, dominant colours, saturation, warmth, and where the light
  sits in thirds; then the differences in stops ("the capture is 1.4 stops
  darker"). 8-bit files are taken as sRGB and EXR as linear, and an
  argument overrides that. It reads files only and decides nothing. Depth
  and subject masks are left out: the neural COPs for them
  (`neural_layertodepth_moge2`, `neural_layertomask_sam2`) have no weights in
  the 22.0.368 install, so they were not used
  (`houdini_copilot_bridge/image_stats.py`).
- **Several views at once.** `capture_views` puts named directions, a
  turntable or a strip of frames on one labelled sheet, shaded, wireframe or
  see-through, rendered by a separate hython so the viewport is not touched.
- **Poly Haven.** `search_polyhaven` and `import_polyhaven` bring in free CC0
  HDRIs, textures and models as nodes: a dome light, a MaterialX material, or
  a model at its real size in metres. No key. Files are cached under
  `$HIP/polyhaven`; only the Poly Haven site is contacted.
- **AI 3D models.** `generate_3d` makes a textured mesh from text or a
  picture with Meshy, Tripo, Hyper3D Rodin or Tencent Hunyuan3D, and
  `generate_3d_status` imports it into `/obj` in metres, on the ground. It
  states the price and sends nothing until the user agrees.
- **AI images and video.** `generate_image` (Nano Banana) and
  `generate_video` (MiniMax H3) run on fal.ai and can follow a Houdini
  camera. Files go to the scene's `generated` folder; nothing is added to the
  scene. Video asks before it spends; an image does not (about $0.04 at 1K,
  $0.30 at 4K).
- **Generator keys** are environment variables, set before Houdini starts:
  `FAL_KEY`, `MESHY_API_KEY`, `TRIPO_API_KEY`, `RODIN_API_KEY`, or
  `HUNYUAN_SECRET_ID` with `HUNYUAN_SECRET_KEY`. The provider bills you. The
  generators are tested against stand-ins of these services
  (`tests/real_fal_media.py`, `tests/real_model3d.py`).
- **Gaussian splats.** `import_gaussian_splat` loads a trained `.ply` as an
  editable network, upright and with the ground at y = 0, with an optional
  collision mesh and an import to the stage for Karma XPU. A splat has no
  true size, so check it and set `scale`.
- **Retopology and rigging.** The `retopology` playbook covers Remesh, Quad
  Remesh and topology transfer; `rigging-kinefx` covers skeletons, skin
  weights, deformation, APEX autorigs and retargeting.
  `tests/real_playbooks_new.py` checks both under hython.
- **Fracture-ready models.** A model made to be destroyed is built as closed
  solids that meet flush or are one union, named per part, with thin parts
  (glass) as real solids. `check_model` also reports `self_intersections`,
  `overlapping_pieces` (with `overlaps`, `overlap_depth_max` and
  `enclosed_pieces`: a render seats joined parts, a fracture does not), `thin`, and `fracture_ready` with its
  `fracture_blockers`; the rules were calibrated against real
  `rbdmaterialfracture` runs (`tests/real_houdini.py` fractures the test
  shapes and compares). The `model_fracture_ready` golden task fractures
  the answer and checks that the pieces are closed and keep the volume.
- **Big models by parts.** A machine, vehicle or rig of many sections is
  written down before it is modeled (`modeling-by-parts` playbook,
  `houdini_copilot_bridge/parts_spec.py`): a parts file of numbers with an
  envelope per section, what attaches to what, and an `interfaces` block
  that says who builds each joint. `check_parts_spec` checks the file by
  arithmetic (sections leaving the bounds, attached sections that do not
  meet, unattached ones that clash, joints no interface covers);
  `build_part_standins` lays it out as one subnet per section holding a box
  of its envelope, merged into `OUT`, in one undo step, and on a re-layout
  resizes only untouched stand-ins; `check_parts_assembly` measures the
  built model surface to surface and names the section that must change,
  quoting its interface. Items can be boxes or cylinders, turned at an
  angle or repeated round an axis (a bolt circle, vanes), and every copy is
  checked by its real shape. Both checks also report sections nothing holds
  up (each must reach the ground or attach to something that does, unless
  marked `floats`), attached sections that meet only at an edge or whose
  items never touch, and parts that rest off-centre and would tip. The
  golden tasks `model_by_parts_fan` and `texture_crate` score a parts-built
  model and a model ready to texture. The three tools are reached through `more_tools`;
  `tests/real_parts.py` runs the whole flow in hython.
- **Licence.** `license.py` detects the licence tier and tells the assistant
  what it cannot do, so it does not attempt a restricted render size or
  export.
- **Tools menu** (`_tool_entries` in `panel.py`): `recipes.py` (browse and
  deterministically rebuild kept recipes), `learnpaths.py` and
  `learnpaths/*.md` (lesson paths for Teach; the completion check is sent
  to the mentor as hidden context and a lesson is ticked off when the reply
  ends with "Lesson complete."), `health.py` (a scan that cooks nothing),
  `batchqueue.py` (ROPs and caches run frame by frame in-session with a
  memory check), `projectnotes.py` (`<project>/.copilot/notes.md`),
  `feedback.py` (anonymised report with an exact preview, and the update
  check; both talk to the hub, see below).
- **Film shots, ready made.** `setup_effect` (`houdini_copilot_bridge/setups/`,
  reached through `more_tools`) builds a whole shot in one call: `metal_title`,
  `block_flip`, `dust_transition`, `glass_burst`, `silk_drape`, `water_floor`,
  `fire_quench`, `light_trails`, `shockwave_haze`, `finish`, `measure_light`,
  `steady`, `shot_list` and `assemble`. Plain words find them
  (`playbooks.suggest_setups` adds a `[setups]` line to the message). Each one
  makes its geometry, camera, lights, materials and Karma node and is lit round
  the user's own object. `tests/test_setups.py` builds every one in hython.
- **It looks at its work.** `look_at` shows the assistant picture files, EXR
  layers, strips of frames and the difference of two pictures, with or without
  a window. `turn_gate.py` holds a Build turn open when a model was not checked
  or a film shot was built and no rendered frame of it was opened.
- **Shot list.** `$HIP/shots.json` (`shots.py`) names shots, frame ranges and
  approvals. Renders, caches and jobs refuse to write files of an approved
  shot or anything under `locked`.
- **Build without a window.** `tools/build.py` runs one Build from the command
  line (`headless_build.py`; see `--help`). It saves into the scene file it is
  given, unlike the panel, and first keeps a copy of it as it was in
  `<name>.copilot/`; `--save-as` leaves the scene alone.
- **A note to a running Build.** Text sent while a Build works reaches it
  between two tool calls.
- **Jobs and slow calls.** `start_job` runs a render, cache, sim, cook or
  program in its own process (`jobs.py`; a node job renders a copy of the
  scene saved with `mwrite -n`, `jobnode.py`), and `wait_job` waits for it
  without Houdini. A job is done when its outputs are new on disk, whatever
  the exit code says, and its state survives closing Houdini. A tool call
  that takes over a minute is not a failure: it goes on, and `wait_job`
  collects its result (`calls.py`).
  A job starts only with 10 GB of memory and of commit free (a fifth on small
  machines) and, for a render on a graphics card, when a card is free, one
  render per card (`turns.py`). The newest job is paused when memory runs
  short; `stop_job` ends one. A job that failed or was cut short goes on from
  the files it has with `start_job` and its id as `resume`. `HOUDINI_COPILOT_KEEP_GB` and
  `HOUDINI_COPILOT_JOB_SPACING` (seconds between starts) change the limits.
- **Picture checks.** `check_flicker` and `check_shots_match` measure rendered
  sequences and shots (`picture_checks.py`). Karma nodes that Copilot creates
  also write depth, normal and albedo (`render_layers.py`).
- **Node menu and error prompt.** `houdini/OPmenu.xml` calls `nodemenu.py`,
  which calls `panel.open_and_send`. `errorwatch.py` polls the viewed
  network for erroring nodes without cooking.
- **Older Houdini.** The panel tells the assistant which version it runs in
  and has it look up every node before using it (`TESTED_HOUDINI` in
  `panel.py`).
- **Hardware limits.** `hardware.py` reads RAM, cores and GPU and turns them
  into simulation budgets that go with every Build message; a watchdog stops
  the turn and interrupts the cook when memory is about to run out.
- **Your own tools.** `mytools.py` lists the user's personal digital assets.
  Only the ones they describe (Settings > My tools) are offered to the
  assistant, with that description and nothing else; `guard.py` removes any
  node of an undescribed personal tool that a tool call creates. A tool's
  contents and source code are never read by the assistant and never
  shared.
- **Asset libraries.** `assetlibs.py` lists folders of ready-made assets
  the user points at (Settings > Asset libraries): file names only, nothing
  is opened, and the catalog stays in `~/.houdini_copilot/assets*`. The
  prompt names the libraries; the `find_assets` tool (knowledge server)
  returns paths and how each format is brought in: a workflow the user
  showed (`capture_workflow`, selected nodes kept as a recipe), their notes,
  then the standard node (`IMPORT`). The hub gets only that recipe;
  `sharing.queue` replaces asset names in a request with `<asset>`.
- **AI Workspace desktop.** `extras/AI_Workspace.desk` docks Copilot on the
  left of the viewer. Copy it to `Documents/houdini22.0/desktop/` and pick
  **AI_Workspace** from the desktop menu.

## Your library

The assistant can search your own project files and the courses you bought.
Index them once (local, no model involved; reruns only pick up new files):

```
.venv/Scripts/python.exe -I tools/library/scan.py "D:/Houdini courses"
.venv/Scripts/python.exe -I tools/library/index.py
```

`scan.py` finds scenes, HDAs, subtitles and VEX files (also inside zips) and
dumps every scene through hython, `.hip` first, then `.hiplc`, then `.hipnc`,
never saving anything. `index.py` builds `~/.houdini_copilot/library/library.db`.
When that file exists, new chats get four read-only tools in every mode:
`search_library` (code, notes, lesson transcripts), `find_library_scenes`,
`get_library_scene` and `get_node_usage`. Start a new chat after indexing.

Users do the same from Settings > **Scan a folder** (`libscan.py` runs the
two commands in the background). The assistant is told never to name a
course, file or path, and the panel shows every knowledge lookup as
"Copilot knowledge" (`KNOWLEDGE_TOOLS` in `panel.py`).

## The hub: shared library, feedback, updates

Every copy can talk to one small server, the hub, at
`https://hub.klawsfx.com` (`sharing.DEFAULT_ENDPOINT`). It does three things:
collects anonymised recipes, receives feedback reports, and says which
version is the latest.

**Knowledge goes both ways.** Recipes are uploaded, reviewed by the
maintainer, and the approved ones are published as one pack that every copy
downloads about once a day and searches next to the user's own kept recipes
(`sharing.READ_SHARED = True` on the client, `COPILOT_PUBLISH=1` on the
server; either one off and nothing comes back).

A recipe is text written by a stranger, and Build can run Python. So a
conversation that has read another user's recipe is marked
(`sharing.search_marked` writes `shared/read/<conversation>.mark`; no mark,
no shared recipe), and from then on `guard.py` shows the user every call
that runs or plants Python or HScript before it runs, with all of its code:
`execute_python`, `execute_hscript`, script parameters, asset files and their
sections, and every expression or backtick text that calls more than the maths and
lookups in `sharing_schema.HSCRIPT_FUNCTIONS`. Run it, run all in this chat, or
don't run; with nobody to ask it does not run. Nodes, plain parameters and
expressions, and VEX are not held up. A handler that writes Python for a node
puts values in with `repr` (`lops_handlers._literal`), never between quotes.

What the user controls (Settings > Shared library, `sharing.prefs()`):

- **Share anonymised recipes** (`share`, on by default).
- **Never contact the Copilot server** (`offline`): no upload, no download,
  no update check; feedback is saved to a file instead.
- Nothing contacts the hub before the first-run notice has been seen
  (`noticed`), checked in the panel (`_contact_server`) and again inside
  `sync_pack`, `flush` and `feedback.latest`. Feedback is the one exception:
  it is sent only when the user presses Send after the preview.

Recipes:

- A Build that is kept is captured by `sharing.capture` and saved under
  `~/.houdini_copilot/shared/local/` (`sharing.keep`), shared or not. These
  local copies are what `search_shared_recipes` and Tools > My recipes use.
- `sharing_schema.validate(record, local=True)` is the form that stays on
  the user's computer: it keeps the user's own Python, scripts and node
  names. `validate(record)` is the **shared form**, the only one that is
  queued (`sharing.queue`), sent (`sharing.flush` validates again) or stored
  by the server. `RULES` is its version; bump it when the rules get
  stricter.
- The shared form carries node types, wiring, numbers, toggles, HScript
  expressions that only call functions in `HSCRIPT_FUNCTIONS`, VEX and
  OpenCL text without comments, and one-line values that look like Houdini
  syntax (group and attribute patterns, menu tokens, at most 80 characters).
  It never carries Python, shell, backticks, script or command parameters,
  file or output paths, host names, anything that looks like a secret
  (`SECRET_PARM_NAMES`, dropped in the local form too), prose, or the names
  given to nodes (they become `scatter1`, `attribwrangle1`, ...). Nodes that
  run programs (every TOP and ROP, schedulers, Python and script nodes) keep
  numbers and toggles only. Custom assets are recorded as
  `<Category>/custom_asset`, with settings only when the user described the
  tool under My tools. The request is sent as typed, cut to 200 characters,
  with the user name, machine name and paths blanked.
- `scanshare.py` builds the same kind of recipe (`kind: "scan"`) from the
  scanned folders a sharing user did not untick. Subtitles and asset files
  are never sent. A library scanned before this existed has to be dumped
  again first: `scan.py "<root>" --redump-old`.
- Unicode is cleaned on the way in (`clean_text`): control, bidi and other
  invisible characters are removed, combining marks are capped, ordinary
  non-Latin text is kept.

Updates (`feedback.py`): the check runs when the panel opens, at most once
an hour, behind the same `offline` and `noticed` settings. It reads GitHub's
latest-release API for this repository and falls back to the hub's
`/v1/version`. From the answer it takes only a version of digits and dots
and the Setup's size and SHA-256; every link is built locally
(`release_url`, `setup_url`). **Update** downloads the Setup over HTTPS
(redirects only to GitHub's own hosts, 300 MB and 20 minute caps), refuses
it without a matching SHA-256, or when the hub does not name the same SHA-256
for that version (`confirmed`: a release page in the wrong hands is not
enough), then runs it with `/VERYSILENT` into the
folder this copy runs from. Only a copy the Setup installed updates itself
(`install_kind`); anything else opens the release page.

Client safety (`sharing.py`, `feedback.py`): every request goes through
`sharing.open_url`, which has a hard overall deadline and refuses redirects
to another host or scheme. A redirected `HOUDINI_COPILOT_HOME` (tests)
never reaches the real hub unless `HOUDINI_COPILOT_SHARE_URL` is set too,
and that variable set to nothing switches the hub off.

The server (`server/app.py`, Python standard library, SQLite, one
container; image `ghcr.io/klawsfx/copilot-hub`, built by `.github/workflows/hub-image.yml`, deployed by
hand):

- Runs without special rights: own user, read-only files except `/data` and a
  32 MB `/tmp`, no capabilities, `no-new-privileges`. The process limit is 800,
  because 300 held connections take about 514 threads; at 400 visitors were
  turned away. In Coolify this is one setting, "custom docker run options":
  `--read-only --tmpfs /tmp:size=32m,mode=1777 --cap-drop ALL --security-opt
  no-new-privileges:true --pids-limit 800`.
- Stores the recipe, the day and the review state, and no address, account
  or access log. Addresses are used in memory only, for rate limits.
- Every request, GETs included, counts towards 120 a minute per sender and 600
  per network; beyond that the answer is 429 with `Retry-After`. The admin token
  is exempt, so a flood never locks the maintainer out.
- Limits: per sender (IPv4 address or IPv6 /64), per network, and global,
  for attempts and for stored records; byte quotas; a free-disk floor;
  header, body and connection deadlines; a cap on header size and on
  simultaneous connections. Public POSTs must be `application/json`.
- Settings (environment): `COPILOT_ADMIN_TOKEN` (required),
  `COPILOT_DATA`, `PORT`, `COPILOT_BIND`, `COPILOT_TRUST_PROXY` (1 behind
  the proxy), `COPILOT_TRUSTED_PROXIES` (comma-separated IPs/CIDRs of the
  proxy; with `COPILOT_TRUST_PROXY=1`, forwarded addresses are believed only
  from peers inside them, any other peer counts as its own socket address;
  an invalid entry stops startup; unset keeps the old "any private peer"
  rule and logs a warning, because a neighbouring container could then forge
  the headers and dodge every rate limit),
  `COPILOT_LATEST_VERSION`, `COPILOT_LATEST_SHA256`, `COPILOT_DOWNLOAD_URL`, `COPILOT_PUBLISH` (1
  publishes the approved recipes as the pack; unset, the pack is empty).
- Outside the code, on Cloudflare (klawsfx.com zone, Security rules): a
  custom rule blocks every path on the hub host except the ones the server
  has, and a rate-limiting rule blocks a visitor for 10 seconds after 30
  requests of any kind in 10 seconds (the Free plan allows one such
  rule). The origin accepts connections only from Cloudflare. The admin
  paths are not behind Cloudflare Access, because that would also stop
  `review.py`; they rely on the token, the server's lockout after wrong
  tokens, and the rate limit.

Review: `tools/community/review.py` lists pending recipes with a risk line
first, prints everything through an escaper so nothing is hidden in the
terminal, and approves or rejects. It refuses to approve a recipe whose
summary was cut unless `--json` (the whole record) or `--seen-full` is
given; `purge` rejects everything pending. Read before approving.

## Settings

| Variable | Purpose |
|---|---|
| `HOUDINI_COPILOT_CLAUDE` | Path to the `claude` executable if it is not on PATH |
| `HOUDINI_COPILOT_MCP_PYTHON` | Python that has `mcp`, `httpx` and `pydantic` installed |
| `HOUDINI_COPILOT_HOME` | Where sessions, settings and generated motion live (default `~/.houdini_copilot`) |
| `HOUDINI_COPILOT_MOTION_PYTHON` | Python that has Kimodo installed (default `.venv-motion`) |
| `HOUDINI_COPILOT_KEEP_GB` | Memory in GB a job leaves free (default 10, a fifth on small machines) |
| `HOUDINI_COPILOT_JOB_SPACING` | Seconds between two job starts |
| `HOUDINI_COPILOT_PORT` | Port of the in-Houdini bridge (default 8100) |
| `HOUDINI_COPILOT_SHARE_URL` | Address of the hub (overrides the built-in one; set to nothing to switch the hub off) |

## Install by hand

```
uv venv .venv --python 3.12
uv pip install --python .venv/Scripts/python.exe --require-hashes -r tools/requirements.txt
```

`tools/requirements.txt` holds exact versions with the SHA-256 of every file, and
the Setup installs from it, so a package changed on PyPI later is refused. After
an edit of `tools/requirements.in`, or for newer versions, make it again (the
date, two weeks back, leaves out what is too new to be trusted):

```
uv pip compile tools/requirements.in --universal --python-version 3.10 --generate-hashes --no-header --exclude-newer <date> -o tools/requirements.txt
```

`mcp` must stay below 2.0; the MCP server uses the v1 FastMCP API.

Then drop this in `Documents/houdini22.0/packages/houdini_copilot.json`:

```json
{
    "env": [{"HOUDINI_COPILOT": {"value": "C:/path/to/houdini-copilot/houdini", "method": "default"}}],
    "path": "$HOUDINI_COPILOT"
}
```

Restart Houdini. Open the panel from any pane's tab menu (**Copilot**) or
from the **Copilot** shelf. The package also starts the bridge when
Houdini's UI is ready (`houdini/python3.*libs/uiready.py` calls
`bridge.start_at_launch`), and the console prints
`[houdini-copilot] Bridge ready on port 8100`.

## Tests

No Houdini licence or Claude sign-in needed.

```
.venv/Scripts/python.exe -m unittest discover tests
```

`tests/test_providers.py` covers the other-AI path without a key: the real
agent and the real Houdini MCP server run against a stand-in AI service
(`tests/fake_openai.py`) and a stand-in Houdini.

The hub connection has its own suites, all against a server on localhost:
`test_hub_security.py` (server limits and the shared-form rules),
`test_client_hardening.py` (deadlines, redirects, pack handling, reading
shared recipes and the question before code), `test_capture_privacy.py`
(what a captured recipe may contain), `test_sharing.py`, `test_feedback.py`
and `test_update.py` (the release check, the checked download, the silent
install). `test_packaging.py` checks what the Setup ships.
`test_routing.py` covers Auto, `test_check_model.py` the model check,
`test_assetlibs.py` the asset libraries.

Panel smoke test (drives the real panel with a scripted CLI, saves
screenshots, shows nothing on screen), run with Houdini's own Python:

```
set HFS=C:/Program Files/Side Effects Software/Houdini 22.0.508
"%HFS%/python313/python.exe" tests/panel_smoke.py out
```

Use that plain Python, not hython: under hython the smoke test hangs.

Live tests (use a little Claude quota):

```
.venv/Scripts/python.exe tests/live_probe.py
cd tests && ../.venv/Scripts/python.exe houdini_live.py build "Build a spiral staircase"
```

`live_probe.py` needs only a signed-in CLI (Houdini is faked).
`houdini_live.py` drives the real panel in a running Houdini;
`houdini_live.py reload` picks up edited panel code without a restart.

Real Houdini without a window (uses a Houdini licence, no Claude tokens):
every offered tool exists in the bridge, built networks cook, errors are
reported, a Build reverts. `tests/headless.py` is the rig: hython with the
bridge on its own free port, so an open Houdini is left alone.

```
.venv/Scripts/python.exe tests/real_houdini.py -v
```

The same rig runs `real_nodemenu.py`, `real_recipes.py`, `real_health.py`,
`real_batchqueue.py` and `real_learnpaths.py`.

Golden tasks (real model, real windowless Houdini, uses Claude quota). Each
task in `tests/evals/tasks.json` is a prompt plus checks on the scene the
model leaves behind. The report, every task's scene and preview images of
what was built (rendered without a window) go to `out/evals/`, and a task
that passed last time and fails now is marked REGRESSED.
`run_evals.py --preview <run folder>` re-renders the images for an old run.

```
.venv/Scripts/python.exe tests/run_evals.py --self-check     no model: proves the checks
.venv/Scripts/python.exe tests/run_evals.py                  quick tasks
.venv/Scripts/python.exe tests/run_evals.py --slow            plus simulations
.venv/Scripts/python.exe tests/run_evals.py --only staircase --repeat 3
.venv/Scripts/python.exe tests/run_evals.py --only teach_random_scale,teach_lookup_direct
```

After changing the MCP server's tools, regenerate the tool list and re-run the tests;
any new tool is denied in Ask and Teach until it is added to `policy.READ_ONLY`.

```
.venv/Scripts/python.exe tools/gen_tools.py
```

## Releasing

1. Set `__version__` in `houdini_copilot/__init__.py` (digits and dots).
2. `python packaging/build.py` stages the files git tracks and builds
   `out/release/HoudiniCopilot-Setup-<version>.exe` with Inno Setup 6
   (`packaging/setup.iss`). It stops when a new file in a shipped folder is
   not tracked yet, because tracked code may import it: `git add` it, or
   pass `--with-untracked`. The Setup is not code-signed yet.
3. Publish it as a release of this repository under the tag `v<version>`,
   with the Setup attached under exactly that file name. The panel builds
   the release link and the download link from the version, and checks the
   download against the SHA-256 GitHub lists for the asset.
4. Set `COPILOT_LATEST_VERSION` on the hub to the new version and
   `COPILOT_LATEST_SHA256` to the SHA-256 of the Setup you built (take it from
   your own file, not from GitHub), then restart the hub. Until then **Update**
   in the panel refuses to install the new version.
5. When `server/` or `sharing_schema.py` changed, deploy the new hub image
   (tag = commit) after the workflow has built it.
