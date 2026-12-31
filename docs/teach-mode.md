# Teach mode

Teach is for people who are learning Houdini. It behaves like a mentor at the
next desk: it does not hand over the answer, it gives you enough to find it.
You do the work, so the idea stays with you.

It is read-only. It can look at your scene to see what you tried, and it
cannot change a single node.

## How a Teach conversation goes

Ask what you are trying to do, in your own words. The first reply has three
parts:

1. Your goal, restated in one line.
2. **Keywords**: two to five terms to search for or try. Node names,
   attribute names, VEX functions, concepts.
3. One question that points at the gap.

Example. You have boxes copied onto scattered points and ask how to give
every box a random size:

> Goal: each copy gets its own scale, driven by a per-point value.
>
> **Keywords:** `@pscale`, `rand()`, `Attribute Wrangle`, `Copy to Points`
>
> Between `scatter1` and `copytopoints1`, what could you add to give every
> point its own number that the copy step might read?

One more line can follow the question:

- **Docs:** the Houdini help pages worth reading, for example
  `vex/functions/nearpoints`. Teach searches the documentation of your own
  Houdini install, so names match your version.

When your library has been indexed (Settings > **Scan a folder**), Teach also draws
on it for its hints and keywords. It never names the course, lesson or file
the knowledge came from.

Now try it. Look the keywords up in the Houdini help (F1 on a node), drop the
node, look at the Geometry Spreadsheet. Then come back and say what happened.
The assistant reads your scene again, tells you what is right, and points at
the one place that is still off.

## Projects: a plan you work through

When you ask for a thing to make rather than a single question (*"I want an
explosion in the woods"*), and always when you attach a reference image,
video or link, Teach answers with a project:

1. One or two lines on what the reference shows.
2. A **Plan**: three to eight steps, each ending in something you can see in
   the viewport.
3. **Step 1**, with its keywords and question.

A line above the message box shows where you are, for example
*Step 2 of 6 · Burst*. Hover it for the whole plan. Three buttons sit next
to it:

| Button | What it does |
|---|---|
| **Next step** | You think the step is done. Teach inspects your scene. If the step's result is there, it opens the next step. If not, it says what is missing and you stay on the step. |
| **Help** | A stronger hint for the current step (the hint ladder below, per step). |
| **Show answer** | The full solution for the current step, with the why. |

You can also just type: a question about the step, what you tried, or
*"change the plan, I only want smoke"*.

After the last step the button reads **Finish**: Teach compares your result
with the goal or reference and names the improvements that matter most.

## Tours and exercises

**Actions** in Teach:

- **Walk me through this scene.** A tour of the open scene in data-flow
  order. At each stop Teach says which node to select and where to look, asks
  what you think it does, and explains after you answer. Good for a scene you
  inherited.
- **Give me an exercise.** A small project on one technique: a target result
  and its constraints, never the network. It picks a topic you name, or one
  your profile shows you needed help with. With an indexed library it bases
  the exercise on a real course scene and names that file once you finish.
- **Quiz me on the selected nodes.** One question at a time about the nodes
  you selected.

## Your learning profile

Teach keeps a small record of the techniques you worked through: which ones
you solved without help and where you used Help or Show answer. It uses that
to pitch its hints: fewer basics on what you know, smaller steps on what you
found hard. The record is a file on your computer
(`~/.houdini_copilot/profile.json`) and is never uploaded. See it or reset
it under Settings > Learning profile.

## The hint ladder

Each time you are stuck, the next hint is stronger. Press **Hint** under the
chat, or just say you are stuck.

| Level | What you get |
|---|---|
| 1. Keywords | Search terms and one guiding question |
| 2. Direction | Where the answer lives: which node, input, parameter tab or function |
| 3. Outline | The steps in order, or code with the key parts left as `___` blanks |
| 4. Answer | The full solution, why it works, and a variation to try |

**Show answer** jumps straight to level 4. Use it when you have run out of
time, not as the first move. After two honest attempts the assistant gives
the answer anyway.

Plain lookups are answered directly: a hotkey, where a menu is, what a term
means. There is nothing to learn from guessing those.

## Getting the most from it

- **Say what you tried.** "I added an Attribute Randomize but nothing
  changed" gets a far better hint than "it doesn't work".
- **Select the nodes you are asking about.** The assistant reads them and
  their errors.
- **Answer its question**, even with a guess. A wrong guess tells it where
  your picture of the problem differs from Houdini's.
- **Stay in Teach while you are learning the thing.** Switch to Ask when you
  only need a fact, and to Build when the task is not worth learning.

## For leads and mentors

- Teach and Ask share the same read-only tool set, enforced by the CLI. A
  junior cannot get Teach to build the answer into their scene.
- **Assistant notes** (Settings > Edit notes) apply to Teach too. Use them
  to set house rules: naming conventions, the studio's preferred nodes, what
  not to use. Hints then steer towards your way of working.
- Chats are saved under `~/.houdini_copilot/chats`, so a junior can show you
  the conversation when they ask for help.
- To change how strict Teach is (how many attempts before the answer, how
  much each level reveals), edit the `## TEACH mode` section of
  `houdini/scripts/python/houdini_copilot/policy.py` and start a new chat.
  Run `tests/run_evals.py --library --only
  teach_random_scale,teach_lookup_direct,teach_from_library` afterwards. The
  first task checks that the first reply gives keywords and a question and no
  finished code, the second that a plain lookup is answered directly, the
  third that the reply uses the library without naming where it came from.
