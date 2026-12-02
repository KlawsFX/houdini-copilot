# Houdini Copilot

An Ask/Teach/Build assistant panel for Houdini. It runs on Claude through
your Claude Code login (no API key), and can also run on an Anthropic API key
or on any other AI: OpenAI, Gemini, OpenRouter, Mistral, DeepSeek, Grok, Groq,
local models through Ollama or LM Studio, or any OpenAI-compatible server.
For the best results use Claude; that is what it is developed and tested on.

Using it: [user guide](docs/user-guide.md) and [Teach mode](docs/teach-mode.md).

**Status: free beta, version 0.2.0.** Install the Windows Setup from the
[latest release](https://github.com/KlawsFX/houdini-copilot/releases/latest).
Developed and tested on Houdini 22; older versions load it but are
untested.

**Your data, your choice.** Copilot can send anonymised recipes of the
networks you keep to the Copilot team. This is by consent: the first time
the panel opens it explains what would be sent and asks, and nothing is
sent until you have answered. You can opt out at any time in Settings >
Shared library: untick **Share anonymised recipes** to stop sharing, or tick
**Never contact the Copilot server** to stop every contact (no upload, no
download, no update check). Scenes, files and chats are never sent.
Details: [The hub](#the-hub-shared-library-feedback-updates).

- **Ask** is read-only: explains nodes, finds the cause of errors, writes VEX
  or Python for you to apply. Your selection is sent as context.
- **Teach** is read-only and for learning: instead of the answer it gives
  keywords and a guiding question, then stronger hints on request (Hint,
  Show answer), and it reads the scene to see what was tried. It points at
  the Houdini help pages to read and, when your library is indexed, at the
  course or project file that shows the technique.
- **Build** creates networks in the scene, cooks them, repairs errors and
  reports what it built. It never opens, replaces or saves the .hip file.

## Working with it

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

**Beta decision: collect only.** Recipes are uploaded and reviewed by the
maintainer, but they are not given to other users' assistants yet:
`sharing.READ_SHARED = False` on the client (no pack download, no pack
search) and `COPILOT_PUBLISH` unset on the server (`/v1/pack` is empty).
A recipe is text written by a stranger, and Build can run Python without
asking; before reading is switched on, a turn that has read a shared recipe
must ask the user before it runs Python or HScript. That gate is not built
yet. The pack code stays and is tested with the flags patched on.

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

Client safety (`sharing.py`, `feedback.py`): every request goes through
`sharing.open_url`, which has a hard overall deadline and refuses redirects
to another host or scheme. The update link is built locally
(`feedback.DOWNLOAD_PAGE + "releases/tag/v" + version`); the hub only names
a version of digits and dots. A redirected `HOUDINI_COPILOT_HOME` (tests)
never reaches the real hub unless `HOUDINI_COPILOT_SHARE_URL` is set too,
and that variable set to nothing switches the hub off.

The server (`server/app.py`, Python standard library, SQLite, one
container; image `ghcr.io/klawsfx/copilot-hub`, built by `.github/workflows/hub-image.yml`, deployed by
hand):

- Stores the recipe, the day and the review state, and no address, account
  or access log. Addresses are used in memory only, for rate limits.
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
  `COPILOT_LATEST_VERSION`, `COPILOT_PUBLISH` (1 publishes approved
  recipes; leave unset in the beta).
- Outside the code, on Cloudflare (klawsfx.com zone, Security rules): a
  custom rule blocks every path on the hub host except the ones the server
  has, and a rate-limiting rule blocks a visitor for 10 seconds after 30
  POSTs or admin requests in 10 seconds (the Free plan allows one such
  rule). The origin accepts connections only from Cloudflare. The admin
  paths are not behind Cloudflare Access, because that would also stop
  `review.py`; they rely on the token, the server's lockout after wrong
  tokens, and the rate limit.

Review: `tools/community/review.py` lists pending recipes with a risk line
first, prints everything through an escaper so nothing is hidden in the
terminal, and approves or rejects. It refuses to approve a recipe whose
summary was cut unless `--json` (the whole record) or `--seen-full` is
given; `purge` rejects everything pending. Read before approving.

## How it works

```
Copilot panel (PySide, inside Houdini)
  -> Claude:    claude CLI, headless, Houdini tools only
     other AI:  tools/agent/agent.py, an OpenAI-compatible tool loop
     -> MCP server (tools/mcp, run with the .venv in this folder)
        -> Houdini bridge inside Houdini (houdini_copilot_bridge, hwebserver, port 8100)
```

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

## Requirements

- Houdini 22 (20.5+ should load; untested)
- For Claude: the Claude Code CLI, signed in (`claude auth login`) or with an
  Anthropic API key entered in Settings. For another AI: its API key, or a
  local server such as Ollama
- Optional: `uv` (a faster way to create the venv; without it, or if it
  fails, the installer uses `venv` and `pip`)

## Install

Testers run the Setup from the releases page. It installs per user, without
administrator rights, into `%LOCALAPPDATA%\Programs\HoudiniCopilot`, and
runs `install.py` with the Python that ships with Houdini, so no separate
Python is needed.

From a checkout: double-click `install.bat`, or run `python install.py`. It
creates `.venv`, installs the MCP server's dependencies, writes the package
file into every Houdini preferences folder, retires the `fxhoudinimcp.json`
an earlier installer wrote, and checks for the Claude CLI. `--dry-run`
shows what it would do; `--uninstall` removes what it wrote. Details and
troubleshooting: [docs/install.md](docs/install.md).

By hand, the same thing is:

```
uv venv .venv --python 3.12
uv pip install --python .venv/Scripts/python.exe "mcp>=1.8,<2" "httpx>=0.27" "pydantic>=2"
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

## Releasing

1. Set `__version__` in `houdini_copilot/__init__.py` (digits and dots).
2. `python packaging/build.py` stages the files git tracks and builds
   `out/release/HoudiniCopilot-Setup-<version>.exe` with Inno Setup 6
   (`packaging/setup.iss`). The Setup is not code-signed yet.
3. Publish it as a release of this repository under the tag `v<version>`.
   The tag must have exactly that form: the panel builds its update link
   from the version.
4. Set `COPILOT_LATEST_VERSION` on the hub to the new version.
5. When `server/` or `sharing_schema.py` changed, deploy the new hub image
   (tag = commit) after the workflow has built it.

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
`test_client_hardening.py` (deadlines, redirects, pack handling, collect
only), `test_capture_privacy.py` (what a captured recipe may contain),
`test_sharing.py` and `test_feedback.py`. `test_packaging.py` checks what
the Setup ships.

Panel smoke test (drives the real panel with a scripted CLI, saves
screenshots, shows nothing on screen), run with Houdini's own Python:

```
set HFS=C:/Program Files/Side Effects Software/Houdini 22.0.368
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

## Animate (text to motion)

The **Animate** page turns ordered text segments into one motion clip with
NVIDIA [Kimodo](https://github.com/nv-tlabs/kimodo) and imports it as a KineFX
skeleton (`kinefx::mocapimport`, scaled to metres). Kimodo runs in its own
environment; Houdini only launches it.

Status: working. Kimodo 1.0.0 in `.venv-motion` generates on an RTX 2080 Ti
(a card NVIDIA does not list as tested): about 55 s per clip, almost all of it
loading the text encoder on the CPU; the diffusion itself takes about 2 s,
uses 1.5 GB of VRAM and briefly draws close to 300 W. Output is a 78-joint
SOMA skeleton at 30 fps that imports at the right scale (1.73 m), upright and
on the ground. `tests/motion_probe.py` runs one generation exactly as the
page does; the page itself is otherwise tested with a stand-in generator
(`tests/fake_kimodo.py`).

Install the runtime (about 3 GB for PyTorch, then about 16 GB of model
downloads on first use). Kimodo builds a small C++ extension, so it needs
Visual Studio Build Tools and CMake; installing `cmake` into the same
environment and putting it on PATH for the build is enough:

```
uv venv .venv-motion --python 3.11
uv pip install --python .venv-motion/Scripts/python.exe torch --index-url https://download.pytorch.org/whl/cu126
uv pip install --python .venv-motion/Scripts/python.exe cmake
set PATH=%CD%\.venv-motion\Scripts;%PATH%
uv pip install --python .venv-motion/Scripts/python.exe "git+https://github.com/nv-tlabs/kimodo.git"
```

Kimodo's text encoder is the gated `meta-llama/Meta-Llama-3-8B-Instruct`:
request access on its Hugging Face page, create a read token, then run
`.venv-motion\Scripts\hf.exe auth login`.

Things to know:

- The text encoder alone needs about 14 GB of VRAM, so the page runs it on the
  CPU (`TEXT_ENCODER_DEVICE=cpu`); the motion model then needs under 3 GB.
- NVIDIA lists RTX 30-series and newer as tested. Older cards are untested.
- Each segment is at most 10 s. Output is 30 fps on the SOMA skeleton.
- Code is Apache-2.0; the SOMA checkpoints are under the NVIDIA Open Model
  License. The Llama encoder has Meta's own licence.

Not built: video to motion (NVIDIA GEM-X, which writes SOMA parameters rather
than BVH, so it needs a converter) and real-time control (NVIDIA ARDY, which
is Linux-only).

## Licence

Houdini Copilot is source-available under the Apache License 2.0 with the
Commons Clause ([LICENSE](LICENSE)). In short: you may use it, including
for paid work in Houdini, change it and fork it; you may not sell it, or a
product or service whose value comes mainly from it. The bundled Houdini
bridge and MCP server are derived from an MIT-licensed project and keep
that notice ([LICENSES](LICENSES/README.md)). The Setup is free.

## Settings

| Variable | Purpose |
|---|---|
| `HOUDINI_COPILOT_CLAUDE` | Path to the `claude` executable if it is not on PATH |
| `HOUDINI_COPILOT_MCP_PYTHON` | Python that has `mcp`, `httpx` and `pydantic` installed |
| `HOUDINI_COPILOT_HOME` | Where sessions, settings and generated motion live (default `~/.houdini_copilot`) |
| `HOUDINI_COPILOT_MOTION_PYTHON` | Python that has Kimodo installed (default `.venv-motion`) |
| `HOUDINI_COPILOT_PORT` | Port of the in-Houdini bridge (default 8100) |
| `HOUDINI_COPILOT_SHARE_URL` | Address of the hub (overrides the built-in one; set to nothing to switch the hub off) |
