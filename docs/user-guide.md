# Houdini Copilot: user guide

Copilot is a chat panel inside Houdini. It sees the scene you have open, the
network you are looking at and the nodes you have selected. It answers with
Claude through your Claude account by default, and can use an API key or
another AI instead (see [Choose your AI](#choose-your-ai)). Installation is one step:
see [Install](install.md).

## Open it

Pick **Copilot** from any pane's tab menu, or click the **Copilot** shelf
tool.

The panel, top to bottom:

- **Mode bar** (top left): Ask, Teach, Build, Animate.
- **Three buttons** (top right): new chat, recent chats, settings.
- **The conversation.** An empty chat shows example prompts; click one to
  put it in the message box.
- **Context line**: the network you are in and how many nodes are selected.
  This is sent with every message. The dot is green when Houdini is attached.
- **Message box.** Enter sends, Shift+Enter adds a line. Under it: Attach,
  the microphone, Actions, the AI and model in use (click to change), and
  Send.
- **Status line** at the bottom: what the assistant is doing, or what is
  missing before it can run.

## What it covers

All of Houdini, in every mode:

| Area | Examples |
|---|---|
| Modeling | procedural models, booleans, copies and instancing, UVs, loops, retopology |
| Scripting | VEX wrangles, Python, digital assets with their own interface |
| Simulation | Pyro, FLIP, RBD and destruction, Vellum, particles |
| Terrain | heightfields, erosion, masks, scattering |
| Animation | keyframes and channels, constraints, KineFX and APEX rigs, skinning, retargeting |
| Look | USD and Solaris layout, lights, MaterialX and Karma materials, textures in Copernicus |
| Rendering | Karma CPU and XPU, faster and cleaner renders, AOVs and render passes |
| The finished model | hard-surface, organic, curve-based and architectural modeling to a clean, bevelled, closed, UV-ready standard, measured by a model check |
| Big models by parts | machines, vehicles and rigs of many sections, planned as a file of numbers, checked before modeling, laid out as boxes and built section by section |
| The finished shot | layering effects and assets so they read as real, the lighting that suits each kind of scene, which lens and camera position to use |
| Film shots | ready-made titles, transitions, glass, silk, water, fire and light trails, film finishing and the finished video file (see [Film shots](#film-shots)) |
| Pipeline | caches, Alembic, USD and FBX export, PDG and TOP networks |

For each area the assistant has a playbook: the standard workflow, the
settings that matter, how to check the result and what to avoid. Every node
a playbook names is checked against the installed Houdini. The assistant
reads the playbook it needs before it builds or teaches, and falls back to
Houdini's own documentation for anything else.

## Pick a mode

The buttons at the top left choose how the assistant behaves. You can switch
between Ask, Teach and Build inside one conversation.

| Mode | Changes your scene | Use it to |
|---|---|---|
| **Ask** | No | Get an explanation, find the cause of an error, get VEX or Python to apply yourself |
| **Teach** | No | Learn: get hints and keywords and work the answer out yourself |
| **Build** | Yes | Have a network created, cooked, checked and repaired for you |
| **Animate** | Adds a skeleton | Turn a text description into a character motion clip |

Ask and Teach are read-only by construction. The scene-changing tools are
switched off for those modes, so nothing you type can make them edit a node.

No mode ever opens, replaces or saves your `.hip` file.

### Ask

Select the nodes you mean, then ask. "This node" and "here" refer to your
selection and the network you are in.

- *What does the selected node do?*
- *Why is this node erroring, and how do I fix it?*
- *Write VEX that colours points by height.*

**Actions > Analyze selection** sends the selected nodes with their
non-default parameters, wiring, errors and warnings in one go. Use it for
"what is going on in this setup?". **Explain this scene** gives the stages in
data-flow order and what someone taking the scene over must know.

### Teach

For learning. Instead of the answer you get a nudge, and a stronger one each
time you ask. See [Teach mode](teach-mode.md) for the full description.

### Build

Describe the result you want. The assistant states a short plan, builds,
cooks, reads the errors, repairs them and reports the node paths and the
parameters worth changing.

- It adds new nodes in their own container. It leaves your existing nodes
  alone unless you ask it to change them.
- **Revert this build**, under the reply, undoes exactly that turn. If you
  edited the scene afterwards it only removes the nodes the turn created.
  Older builds can be reverted too, see [Reverting builds](#reverting-builds).
- **It looks at the result.** A model is measured, and a film shot is rendered
  for one frame and opened, before the assistant calls it finished.
- **You can talk while it builds.** Type a remark and press Enter: it reaches
  the running build.
- Simulations are built as drafts (coarse, few substeps) and the reply says
  which settings to raise for final quality. Nothing is cached to disk unless
  you ask.

Be specific about numbers and controls: *"12 steps, each 0.2 high, step count
on a parameter"* gets a better result than *"some stairs"*.

**It asks before large builds.** For a simulation, a setup of more than about
ten nodes, or a change to your existing nodes, Build first replies with its
plan and *Ready to build?*. Press **Build it**, or type what to change. To
have every build ask first, tick *Build: always show the plan and wait for my
OK* in Settings; the planning turn then runs with read-only tools.

**Actions** in Build:

| Action | What it does |
|---|---|
| **Fix my scene** | Finds every node with an error in the network you are in and repairs it with the smallest change, then lists node, problem and fix. Revert undoes it. |
| **Make 3 variations** | Three takes of the selected setup (or the last build), side by side, each with one clear difference. Say which one to keep and the others are removed. |
| **Save selection as an HDA** | Turns the selected nodes into a digital asset with the main controls on its interface, saved in your `otls` folder. |
| **Light and render it** | A light rig, materials, camera and a small draft render. With a reference image attached it reads the lighting from the picture first. |

Build can change nodes, but it can never start a new scene, load one or save
your `.hip` file. Houdini itself refuses those when they come from the
assistant, whatever it is asked.

### Animate

A page of its own. Write the motion as ordered segments, one full sentence
each (*"A person walks forward."*), up to 10 seconds per segment. The clip is
imported as a KineFX skeleton. It needs the extra motion runtime described in
[Animate](animate.md).

## Choose your AI

Open **Settings** (the sliders button, top right) and pick a provider.

| Provider | What you need |
|---|---|
| **Claude (your Claude account)**, recommended | Claude Code installed and signed in (`claude auth login`). No key. |
| **Claude (Anthropic API key)** | Claude Code installed, plus an Anthropic API key |
| OpenAI, Google Gemini, OpenRouter, Mistral, DeepSeek, xAI Grok, Groq | That service's API key and a model name |
| Ollama, LM Studio (local) | The local server running, and a model that supports tool calling |
| Other (OpenAI-compatible URL) | The server's base URL, a model name, and a key if it needs one |

For the best results use Claude. Copilot's building, checking and teaching
behaviour is developed and tested on Claude. Other AIs work through the same
tools and the same read-only rules, but expect weaker results on larger
builds, and small local models often cannot drive the tools at all.

For a provider with a key:

1. Paste the key. It is stored encrypted for your Windows account and is
   never shown again; **Remove** deletes it.
2. Press **Load models**. This also tests the URL and the key.
3. Pick a model. If the list is empty, type the model name.
4. Untick *This model can read images* for text-only models.
5. **Save.**

The button next to Send shows the AI and model in use. Click it to switch
model without opening Settings. Switching to a different AI in the middle of
a chat keeps the text on screen, but the new AI starts without memory of it.

With another AI, PDFs are not read (images and text files are), and a few
specialist tool groups (USD, TOPs, COPs, rendering) are reached through an
extra lookup step, because most services cap the number of tools.

## Work from a reference

Show what you want instead of describing it. *"An explosion in the woods,
like this"* plus a picture or a clip is enough to start in Build or in Teach.

- **Files:** Attach > Files, drag them onto the panel, or paste an image.
  Images, video, another `.hip` file, PDFs and text files, up to 8 per
  message.
- **Links:** paste a link into the message box, type it inside your message,
  or use Attach > Link. It is fetched before the message is sent:
  - a link to an image or a video file is used as that image or video;
  - a YouTube, Vimeo or similar page gives frames from the first two minutes
    of the video (needs `yt-dlp` and `ffmpeg` installed; without them you get
    the page's preview image);
  - any other page gives its preview image and its text.
- **Video** is read as 8 frames spread over its length, so timing and motion
  come through. Trim a long clip to the part that matters.
- **Build** says what it takes from the reference, builds towards it, then
  compares a viewport capture with the reference and names the biggest
  difference that remains. A draft simulation approximates a reference; ask
  for refinements in follow-up messages.
- **Teach** turns the reference into a step-by-step plan (see
  [Teach mode](teach-mode.md)).

References need an AI that can read images. Claude can. For another AI,
check *This model can read images* in Settings.

## Give it more to work with

- **Assistant notes** (Settings > Edit notes): a text file the assistant
  reads at the start of every new chat. Put your own assets, naming rules and
  preferences there. An example is in `extras/notes.example.md`.
- **My Houdini files** (Settings > Scan a folder): pick a folder of your
  scenes, assets and the courses you bought. Copilot reads them on this computer (it never saves
  or changes them) and learns how you set things up. Start a new chat
  afterwards. Scanning opens each scene in a hidden Houdini, so a large
  folder takes a while; you can stop and continue later.

Copilot never says where a piece of knowledge came from. The transcript
shows **Copilot knowledge** when it looked something up, and a line under
the reply says it was made with Copilot's knowledge. No course, file or
person is named.

## The shared library

Copilot gets better when its users share what worked. When this is available
in your copy, an empty chat shows a one-time notice, and Settings has a
**Shared library** section.

It works both ways. Recipes you share are reviewed by a person, and the
published ones are downloaded to every copy about once a day, so your
assistant searches what other users kept next to your own kept builds.

A shared recipe is text written by someone you do not know. Once your
assistant has read one in a chat, Houdini shows you every piece of Python or
HScript before it runs, for the rest of that chat, with three answers:
**Run it**, **Run all in this chat**, or **Don't run**. Read the code and
run it only if it does what you asked for. Nodes, parameters and VEX are
never held up. A new chat starts clean.

- **What is shared:** when you keep a network that Build made, an anonymised
  recipe of it: node types, wiring, the settings that were changed, VEX and
  expressions, and your request as you typed it.
- **Scanned folders:** when you scan a folder while you share, what Copilot
  learns from its scenes is shared the same way, your own work and courses
  you bought alike. The knowledge is shared, never the files: the scenes,
  videos and lesson text stay on your computer. Comments and sticky notes are
  left out, and folder, archive and file names are blanked. Untick the box in
  the scan window to keep a folder to yourself.
- **If you do not share:** nothing leaves your computer, and you lose
  nothing. Every build you keep is still saved as a recipe on this computer,
  and your scanned files stay indexed here. Copilot checks both in every
  chat. Reverting a build removes its recipe.
- **What is removed first:** your user name, computer name, file paths, scene
  names, node names, URLs, email addresses and IP addresses. File and
  node-reference parameters are left out completely. Files, scenes and chats
  are never sent, and the server keeps no address or account.
- **Your request:** it is sent as you typed it. Leave client or project names
  out of requests if they are confidential.
- **Your own tools:** a recipe shows that one of your tools was used and how
  it was set. What is inside the tool, its network and its source code, is
  never included, even when the asset is unlocked.
- **When:** a recipe waits 10 minutes on your computer first. **Revert this
  build** withdraws it. Builds with errors are never shared.
- **Review:** every recipe is reviewed by a person before it is used.
- **See it yourself:** Settings > *See what is shared* shows every recipe
  that is waiting or was sent, word for word.
- **Opt out:** untick *Share anonymised recipes of the builds I keep* in
  Settings, or choose *Turn sharing off* in the notice. Recipes that have not
  been sent yet are deleted. Nothing is sent until you have seen the notice.

Removal is automatic and cannot understand meaning. If your request text
names a client or a project, that name is part of the recipe until review.
Keep such names out of requests, or turn sharing off for that work.

## Film shots

Say what you want in plain words and Build uses a ready-made setup for it.
Each one makes the geometry or simulation, camera, lights, materials and a
Karma render node, around your own object when you name one.

| Say something like | You get |
|---|---|
| *Make a gold title that says NOVA on a dark reflective floor* | A bevelled metal title with strip lights |
| *Turn picture A into picture B block by block* | A wall of blocks that turn over |
| *Let picture A blow away like dust and B form out of it* | A dust transition |
| *Turn /obj/ball into glass, make it burst and come back together* | A glass shell that shatters and returns |
| *Drop a blue silk cloth over /obj/statue* | A cloth simulation that settles on the object |
| *Water splashing onto /obj/floor and spreading* | A water simulation on your floor |
| *A small fire that gets put out by water* | Fire, water and thin smoke |
| *Blue streaks of light flowing around /obj/figure* | Light trails as their own layer |
| *Add a shockwave and heat haze to these frames* | A Copernicus network over your pictures |
| *Finish these frames like a film: warmer, soft glow, light grain* | A Copernicus finishing network, with values per shot |
| *These frames flicker, calm them down* | New, steadier frames; the originals stay |
| *How bright is the light at 0, 1, 0?* | A measured answer |
| *Fire is frames 1 to 48 and approved, lock it* | A shot list; renders and caches then refuse to overwrite that shot |
| *Join these shots into one film for LinkedIn with this sound* | A finished video for YouTube, Vimeo or LinkedIn |

These are starting points, not final shots. They render a draft first, and the
reply says what to raise for the final.

## Renders and caches that take long

Build starts a long render, cache or simulation as its own process, so Houdini
stays usable and closing it does not stop the work.

- A job waits until 10 GB of memory is free, and each graphics card renders
  one job at a time.
- When memory runs short, the newest job is paused.
- A job that was cut short can go on from the frames it already has. Ask for
  it.

## Your computer's limits

A simulation set too fine for the computer it runs on fills the memory, and
Houdini freezes or crashes. Copilot reads your hardware (memory, processor
cores, graphics card) and sizes simulations to it.

- Every Build message carries your computer's limits: how much memory one
  simulation may use, and how many pyro voxels or particles that is, for a
  draft and as a ceiling.
- Build estimates the size before it sets a resolution, keeps drafts small,
  and does not go above the ceiling even when asked. It tells you what your
  computer can hold and offers the largest safe setting.
- While a Build turn runs, Copilot watches free memory. If it is about to
  run out, it stops the assistant, tries to interrupt the cook (as pressing
  Escape would), and tells you why. **Revert this build** undoes the setup.
- Settings > **This computer** shows what was detected and the limits that
  follow.

The limits are estimates, and the ceiling is deliberately cautious. It
protects against the assistant's mistakes. It does not limit what you set
by hand.

## Your Houdini licence

Copilot reads which Houdini licence you run (Apprentice, Indie, Education,
Core or FX) and keeps to what it allows. If a request needs something your
licence does not include, such as a larger render than it permits or an
export format it cannot write, the assistant says so and offers the closest
thing your licence can do, instead of failing halfway. Settings > **This
computer** shows the licence it detected and the limits it applies.

## Your own tools

Copilot can use your own digital assets, the ones you made or bought, but
only if you tell it how they work.

1. Open Settings > **My tools**. Your installed assets are listed (Houdini's
   own and SideFX Labs assets are not, they need no description).
2. Pick a tool and describe it: what it does, when to use it, where it goes
   in the network, and the parameters that matter. **Start from the tool's
   interface** fills in its label, inputs and parameter names for you to
   complete.
3. Save. A filled dot marks the tools the assistant can now use.

What you can rely on:

- **No description, no use.** A tool you have not described is never used.
  Houdini itself refuses it: if the assistant tries to create one, the node
  is removed and the assistant is told why.
- **Your description is all the assistant gets.** It does not open a tool or
  read what is inside it.
- **The source stays with you.** A tool's contents (its network, VEX,
  scripts) are never sent anywhere. If you share recipes with the shared
  library, a recipe shows that the tool was used and how it was set, never
  what is inside it.

Descriptions are stored on your computer, in `~/.houdini_copilot/tools.json`.

## Your asset libraries

If you keep folders of ready-made assets (buildings, trees, rocks, cars,
props), tell Copilot where they are and it will use them instead of
modelling a stand-in.

1. Open Settings > **Asset libraries** and press **Add a folder**. Copilot
   lists the asset files it finds by name: USD, FBX, Alembic, OBJ, bgeo,
   glTF, VDB and digital assets. It opens none of them.
2. Give the library a name and write notes on how its assets are used: units
   and up axis, where the materials are, what the folders mean.
3. Optional: show your own way of bringing an asset in. Load one asset of
   the library into the scene the way you like it, select those nodes and
   press **Learn from selected nodes**. Copilot builds the same network for
   the other assets. **Forget** goes back to Houdini's standard nodes.

Then just ask: "line the road with oak trees from my library", "which cars
do I have?". Press **Scan again** after you add files to a folder.

What you can rely on:

- **The assets stay where they are.** Copilot loads a file from its folder.
  It does not copy, move, rename or change anything in a library.
- **The assets are never uploaded.** The files, their names, the folder
  names and your notes stay on this computer and are not sent to the Copilot
  hub.
- **Only the workflow is shared, and only if you share recipes.** A workflow
  you showed, or a build that used an asset, is shared like any other
  recipe: node types, wiring and settings, with no file path. An asset's
  name in your request is replaced by `<asset>`.

The list is stored on your computer, in `~/.houdini_copilot/assets.json`
and `~/.houdini_copilot/assets/`.

## Free assets from Poly Haven

Ask for a sky, a surface or a prop in Build: *"light it with a cloudy sunset
HDRI from Poly Haven"*, *"put a mossy rock texture on the ground"*. Copilot
searches [Poly Haven](https://polyhaven.com), downloads the asset next to your
scene (`polyhaven` folder) and builds the light, material or model as nodes,
at its real size. The assets are free (CC0) and need no key. Only your search
goes out, nothing from the scene. Houdini waits while a file downloads, so
start with 1k or 2k.

## AI generators

These are optional, work in Build, and use your own account with each service,
which bills you.

| Ask for | Service | Environment variable |
|---|---|---|
| A 3D model from text or a picture | Meshy | `MESHY_API_KEY` |
| | Tripo | `TRIPO_API_KEY` |
| | Hyper3D Rodin | `RODIN_API_KEY` |
| | Tencent Hunyuan3D | `HUNYUAN_SECRET_ID` and `HUNYUAN_SECRET_KEY` |
| An image or a video clip | fal.ai | `FAL_KEY` |

Set the variable in Windows (search for *Edit environment variables for your
account*) and restart Houdini. These keys are not entered in Copilot's
Settings.

- **3D models** arrive in `/obj`, scaled to metres and standing on the ground.
  They suit props and background pieces; expect to check and clean the mesh.
- **Images** can follow one of your cameras: the shot is captured and used as
  the layout. **Video** follows a camera move of 2 to 15 seconds. Both are
  saved in the `generated` folder next to your scene and add no nodes.
- **Cost.** 3D models and video state the price and wait for your yes. An
  image is made straight away, at about $0.04 (1K) to $0.30 (4K). Prices
  change; the provider's page is the real figure.
- **What is sent:** your prompt, the pictures you give, and for a camera shot
  the captured frames. They go to the service you use, not to the Copilot
  team. Do not use them for confidential work the service may not see.

## Gaussian splats

Give Build the path of a trained splat (`.ply`) and it becomes a network you
can edit, upright and on the ground, optionally with a collision mesh, and on
the stage for Karma XPU. A splat has no true size: say how large something in
it is if the scale looks wrong.

## The Tools menu

The four-tile button at the top right of the panel opens these.

### My recipes

Every network that Build made and you kept is saved on your computer as a
recipe. **My recipes** lists them with a search box and a preview.
**Rebuild in scene** recreates the network in the open scene without using
the AI, and one Ctrl+Z removes it again. **Delete** forgets a recipe.

### Learning paths

Sixteen short courses for Teach. Six cover the tools: Houdini basics, VEX
basics, Pyro basics, RBD basics, Vellum basics, and Solaris and Karma
basics. Four cover the craft that makes a result look finished: Layering an
effect, Set dressing, Lighting a scene, and Camera and lens. Six cover
modeling to a finished standard: Hard-surface modeling, Organic modeling,
Curves and profiles, Modeling buildings, Fracture-ready models, and
Finishing a model. Each has five to seven
lessons, and every lesson is a small project you build while the mentor
guides you. Pick a lesson and press **Start lesson**. When the mentor has
checked your scene and the lesson's goal is met, the lesson is ticked off
and the next one is offered. Your progress stays on your computer.

### Scene health check

Scans the open scene without cooking or changing anything and has the
assistant explain what it found: nodes with errors and warnings,
simulations that are not cached to disk, missing files and broken node
references, risky settings such as very high point counts or tiny voxel
sizes, branches nothing uses, and animated parameters high up a chain that
force everything below to recook. Switch to Build to have a finding fixed.

### Overnight queue

Line up the caches and renders of the scene, set their frame ranges, press
**Start** and leave. Copilot runs them in order inside this Houdini, one
frame at a time, checks free memory before every frame and stops safely
before the computer runs out. A job that fails does not stop the ones after
it. **Open last report** shows what ran, how long it took and what failed.
Leave Houdini open while it runs.

### Project notes

Notes that belong to one project: naming, units, frame range, where things
are saved. Every chat opened in that project reads them, on top of your own
assistant notes. They are stored in the project folder (`.copilot/notes.md`
next to the scene, or in `$JOB`), so a team can share them. Save the scene
first.

### Send feedback

Describe what happened and send it. The window shows exactly what is sent:
your text, the versions of Copilot, Houdini and your system, the AI in use,
and the names of the last tools and errors. No message text, file, scene,
path or name is included. When the report cannot be sent (no internet) it
is saved to a file you can email.

### Updates

When a newer Copilot is out, a line at the top of the panel says so, with an
**Update** button. The Tools menu has the same entry. If you installed with
the Windows Setup, one click downloads the new version, checks it, and
installs it in the background. Restart Houdini when the line says it is
installed. Otherwise the button opens the release page. Update waits while
Copilot is answering.

## Right-click a node

Right-click any node in the network editor and open **Copilot**:

- **Explain this node** answers in Ask.
- **Fix this error** appears when the node has an error and repairs it in
  Build.
- **Teach me this node** starts a Teach conversation about it.

With several nodes selected, the request covers all of them.

## When a node goes red

When a node in the network you are looking at gets an error, a
**Fix error on ...** button appears above the message box. Click it to have
Build fix it, or the small cross to wave it away. It stays quiet while the
assistant is working.

## Reverting builds

Every build in a chat keeps its own **Revert** link. Reverting the newest
one undoes just that build. Reverting an older one also undoes every build
made after it, newest first, and asks before it does. The 20 most recent
builds of a chat can be reverted; starting a new chat clears them.

## Older Houdini versions

Copilot is developed and tested on Houdini 22. It also loads in older
versions, tells the assistant which version it is in, and has it look up
every node before using it. Expect an occasional second attempt where a
node was renamed. Older versions have not been tested yet.

## Voice

The microphone button opens Windows voice typing (the same as Win+H) in the
message box. Speak, then press Enter. Copilot does not record or process
audio itself. The button is hidden on other systems.

## Usage

The line under each reply shows the time, the tool calls and the tokens the
turn used. The status line shows the total for the chat. Tokens that are only
read again from the cache are not counted. A Claude account is a
subscription, so no cost is shown.
Long chats cost more per message: start a new chat when you change topic.

**With an API key** the price is shown as well:

- In Settings, under the provider, fill in **Price per 1M tokens** (input and
  output) from your provider's pricing page. Copilot ships no prices of its
  own, because they change. Claude through an Anthropic API key reports its
  own cost, so the fields are optional there.
- Each reply then shows what it cost, and the status line shows the chat's
  total and today's total.
- Settings > **Usage and cost** lists tokens and cost for today, the last 7
  days, this month and all time, and this month per AI. **Clear** empties it.
  The numbers are estimates from the prices you entered; your provider's
  invoice is the real figure.

## Chats

- **New chat** forgets the conversation and starts clean. Start one when you
  change topic; answers get slower and vaguer in a very long chat.
- The clock button lists your recent chats. The last chat from the past 24
  hours reopens with the panel.
- The model menu next to Send picks the Claude model for the next message.
  It starts on **Auto**, which sends each request to the smallest model that
  does it well: a quick question, a small change or short work that spells
  out its numbers to Haiku, an ordinary build to Sonnet, an open build, a
  simulation or a model to design to Opus, and a finished shot or a hero
  asset to Fable. If a turn goes wrong or you revert it, the next
  one runs a model higher. If your account does not have a model, Auto says
  so and stays below it; pick Auto again to retry them all. The menu shows the model in use, for example
  "Auto (Sonnet)", and so does the line under each reply. Nothing is sent
  anywhere to decide. Pick a model yourself and every message uses it.
- **Exact versions.** Fable, Opus, Sonnet and Haiku each open a list of
  versions, for example Opus 5.6 or Opus 5.5. "The Claude CLI's choice" and
  Auto use the version your installed Claude CLI picks for that name, which
  can be older than the newest. **Other version…** takes the exact name of a
  model that is not listed yet. The line under each reply names the version
  that ran.
- **Stop** (the Send button while it works) ends the current turn.

## When something goes wrong

| You see | Do this |
|---|---|
| *The Claude CLI is signed out* | Run `claude auth login` in a terminal, then send again |
| *Claude CLI not found* | Install Claude Code and make sure `claude` is on your PATH, or choose another AI in Settings |
| *No API key is saved…* / *No model is chosen…* | Open Settings and finish the provider's setup |
| *The AI service rejected the API key* | Paste the key again in Settings; check it belongs to that provider |
| *This model does not support tool calling* | Pick another model; Copilot needs tool calling to see the scene |
| *Houdini tool server not found* | The `.venv` in the Copilot folder is missing; run Setup again, or `python install.py` in a checkout |
| *The Houdini bridge is not loaded* | Check that `houdini_copilot.json` is in your Houdini `packages` folder (run `python install.py`) and restart Houdini |
| The library is never used | Index it first, then start a **new chat** |
| A Build went the wrong way | **Revert this build**, then say what to do differently |
| A reply claims something that is not in the scene | Ask it to verify; it is told to check with a tool before reporting |

## Good habits

- Select first, then ask. The selection is the cheapest way to say what you
  mean.
- One task per message in Build. Stack the next step on top once the first
  one is right.
- Read the plan line at the start of a Build. If it is wrong, stop and
  correct it before it builds.
- Save your scene yourself before a large Build. The assistant cannot.
