<p align="center">
  <img src="docs/images/hero.jpg" alt="The words Houdini Copilot in chrome letters on a dark reflective floor" width="100%">
</p>

<h1 align="center">Houdini Copilot</h1>

<p align="center">
  A free AI assistant that lives in a panel inside Houdini.<br>
  It explains, it teaches, and it builds networks in your scene.
</p>

<p align="center">
  <a href="https://github.com/KlawsFX/houdini-copilot/releases/latest"><img src="https://img.shields.io/github/v/release/KlawsFX/houdini-copilot?label=download&color=ff8a00" alt="Download the latest release"></a>
  <img src="https://img.shields.io/badge/Houdini-22-ff6a00" alt="Houdini 22">
  <img src="https://img.shields.io/badge/status-free%20beta-3a7bd5" alt="Free beta">
  <a href="https://ko-fi.com/klawsfx"><img src="https://img.shields.io/badge/Ko--fi-support%20the%20work-FF5E5B?logo=ko-fi&logoColor=white" alt="Support the work on Ko-fi"></a>
</p>

<p align="center">
  <a href="https://github.com/KlawsFX/houdini-copilot/releases/latest"><b>Download for Windows</b></a> ·
  <a href="docs/user-guide.md">User guide</a> ·
  <a href="docs/install.md">Install help</a> ·
  <a href="https://ko-fi.com/klawsfx">Support on Ko-fi</a>
</p>

## Four modes

<img src="docs/images/modes.jpg" alt="The panel in its four modes: Ask, Teach, Build and Animate" width="100%">

| Mode | Changes your scene | What it does |
|---|---|---|
| **Ask** | No | Explains nodes, finds the cause of an error, writes VEX or Python for you to apply |
| **Teach** | No | Gives keywords and a guiding question instead of the answer, then stronger hints when you ask |
| **Build** | Yes | Creates the network, cooks it, repairs its errors, checks the result and reports what it built |
| **Animate** | Adds a skeleton | Turns a text description into a character motion clip ([separate setup](docs/animate.md)) |

- It sees your scene, the network you are in and the nodes you selected.
- **Every build can be reverted** with one click.
- **It never opens, replaces or saves your `.hip` file.** Houdini itself
  refuses those calls when they come from the assistant.

## One sentence, before and after

The same sentence typed once into 0.3.2 and into 0.4.0. Nobody helped, and
Copilot rendered the pictures itself with Karma. These are first drafts, for
requests that 0.4.0 has a ready-made setup for. All six, the weak ones too:
[Before and after](docs/before-after/README.md).

*"Make a polished gold title that says NOVA, on a dark reflective floor. Make it look like a film title."*

| 0.3.2 | 0.4.0 |
|---|---|
| ![NOVA in plain white letters on a white floor](docs/before-after/title_before.jpg) | ![NOVA in gold letters mirrored in a dark floor](docs/before-after/title_after.jpg) |

*"Drop a blue silk cloth over /obj/statue and let it settle."*

| 0.3.2 | 0.4.0 |
|---|---|
| ![A jagged blue cloth, half of it lost in black](docs/before-after/silk_before.jpg) | ![A blue cloth settled in smooth folds over a figure](docs/before-after/silk_after.jpg) |

*"I need water splashing onto /obj/broken_floor and spreading over it."*

| 0.3.2 | 0.4.0 |
|---|---|
| ![A white column on a white floor](docs/before-after/water_before.jpg) | ![Clear water running over dark broken slabs](docs/before-after/water_after.jpg) |

## The film

Fire, water, ice, silk and the aura were simulated in Houdini for a short film
that introduces Copilot. It was directed by KlawsFX and built together with AI.
Much of it was made with scripts outside the panel; what was missing in
Copilot became the list of work for version 0.4.0.

| | | |
|---|---|---|
| ![Explosion behind the glass letters PYRO](docs/images/film_pyro.jpg) | ![A water crown splashing on broken stone](docs/images/film_water.jpg) | ![A frozen ball in a dark hall](docs/images/film_ice.jpg) |
| ![Purple silk over a ball with the word VELLUM](docs/images/film_silk.jpg) | ![A walking figure with a green aura](docs/images/film_aura.jpg) | ![The words It builds over a wall of nodes](docs/images/film_network.jpg) |

## New in 0.4.1

Security only; nothing else changes.

- **A secret key for the bridge**, new at every Houdini start. Copilot also
  checks that it is really talking to your Houdini before it sends anything.
- **Web pages cannot read the bridge's answers** any more.
- **Updates install only if** the published file is the one the hub expects.
- **More hidden scripts are found** before nodes and tools from others are
  used, and the question shows the whole script.
- **Links in answers** open web pages only, never programs or files.
- **The hub** stays reachable for others while someone floods it.

Found a problem? See [SECURITY.md](SECURITY.md).

## New in 0.4.0

- **Safer: please update.** Up to 0.3.2, other devices on your network could
  reach the Copilot bridge while Houdini was open. Now it answers only Copilot
  on your own computer.
- **Film shots from one sentence.** Titles, transitions, glass, silk, water,
  fire, light trails, film finishing and the finished video file
  ([list](docs/user-guide.md#film-shots)).
- **It looks at its own renders** before it calls a film shot finished.
- **Long renders, caches and simulations run as jobs** outside Houdini. They
  wait for free memory, share the graphics cards, and can go on where they
  stopped.
- **Approved shots are locked.** Renders and caches refuse to overwrite them.
- **More checks that measure:** flicker between frames, shots that do not
  match, simulations cut off by their own box or piled against its walls.
- **Free assets from Poly Haven**, Gaussian splats, and optional AI generators
  for models, images and video with your own key.
- **Retopology and rigging** playbooks.
- **Talk to a running build**, pick an exact Claude version, or build from the
  command line without a window.

## Install

1. Download the Setup from the
   [latest release](https://github.com/KlawsFX/houdini-copilot/releases/latest)
   and run it. It needs no administrator rights. Windows may warn you, because
   the Setup is not code-signed yet: click **More info**, then **Run anyway**.
2. Restart Houdini and open **Copilot** from any pane's tab menu or the shelf.
3. Choose your AI under **Settings**.

You need Houdini 22 (20.5 and newer should load, but are untested) and one of
these:

| AI | What you need |
|---|---|
| **Claude** (developed and tested on it) | The Claude Code CLI, signed in with your account. No API key needed |
| Claude, OpenAI, Gemini, OpenRouter, Mistral, DeepSeek, Grok, Groq | An API key |
| Local models | Ollama or LM Studio |

Copilot is free. The AI access is your own.

From a checkout, run `python install.py`. Details, macOS, Linux and
troubleshooting: [install](docs/install.md).

## Your data, your choice

Copilot can send anonymised recipes of the networks you keep to the Copilot
team. This is by consent: the first time the panel opens it explains what
would be sent and asks, and nothing is sent until you have answered. You can
opt out at any time in Settings > Shared library: untick **Share anonymised
recipes** to stop sharing, or tick **Never contact the Copilot server** to
stop every contact (no upload, no download, no update check).

Scenes, files and chats are never sent to the Copilot team. Your messages and
what the assistant reads in the scene go to the AI you chose. The optional AI
generators send your prompt and pictures to the service you chose, with your
own key.

Recipes a person has reviewed come back to every copy, so your assistant also
learns from what other users kept. Once it has read one, Houdini shows you any
Python or HScript before it runs. Details:
[the hub](docs/reference.md#the-hub-shared-library-feedback-updates).

## Documentation

| Page | For |
|---|---|
| [User guide](docs/user-guide.md) | Everything the panel does |
| [Teach mode](docs/teach-mode.md) | Learning with hints instead of answers |
| [Install](docs/install.md) | Setup, updates, uninstall, troubleshooting |
| [Animate](docs/animate.md) | The text-to-motion page and its extra runtime |
| [Before and after](docs/before-after/README.md) | How the test pictures were made, with every sentence |
| [Look rig gallery](docs/gallery/README.md) | Camera and light set by one tool, no AI involved |
| [Reference](docs/reference.md) | How it works, settings, tests and releasing |

## Support

Copilot is free and made by one FX artist. If it saves you time, you can
[support it on Ko-fi](https://ko-fi.com/klawsfx). Feedback helps just as much:
Tools > **Send feedback** in the panel, or an
[issue](https://github.com/KlawsFX/houdini-copilot/issues) here.

## Licence

Houdini Copilot is source-available under the Apache License 2.0 with the
Commons Clause and a Studio Size Condition ([LICENSE](LICENSE)). In short:

- **Individuals and studios with fewer than 5 people** (employees and
  contractors, affiliates included) may use it free, including for paid work
  in Houdini, and may change it and fork it.
- **Studios with 5 or more people** need a separate paid commercial licence.
  Ask through the [repository](https://github.com/KlawsFX/houdini-copilot).
- Nobody may sell it, or a product or service whose value comes mainly from
  it.

The bundled Houdini bridge and MCP server are derived from the MIT-licensed
[fxhoudinimcp](https://github.com/healkeiser/fxhoudinimcp) and keep that
notice ([LICENSES](LICENSES/README.md)).

Houdini is a trademark of Side Effects Software Inc. This project is not
affiliated with SideFX.
