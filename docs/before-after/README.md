# Before and after: 0.3.2 and 0.4.0

The same sentence, typed once into the panel of each version, on 31 December 2026.
Every result is here, the weak ones too.

How the test was made:

- **Before** is the public release 0.3.2, **after** is 0.4.0. Both ran in
  Houdini 22.0.508 on the same computer, in Build mode, with Claude Sonnet, and
  opened the same scene.
- One try each. Nobody helped, corrected or chose the better of two.
- The assistant rendered every picture itself with Karma. The pictures are only
  made smaller here. EXR files are shown in sRGB, PNG files as they were written.
- **What the test does not show:** 0.4.0 has a ready-made setup for each of
  these requests, and the setups were developed with these same
  sentences and scenes. A request without one was not tested; expect a smaller
  difference there.
- None of these is a final shot. They are first drafts at draft quality.
- The time is from sending the sentence to the end of the answer, with both
  versions working on the computer at once. Take it as a rough figure.

## A gold title

> Make a polished gold title that says NOVA, on a dark reflective floor. Make it
> look like a film title. Then render one frame with Karma so I can see it.

| 0.3.2 | 0.4.0 |
|---|---|
| ![NOVA in plain white letters on a white floor](title_before.jpg) | ![NOVA in gold letters mirrored in a dark floor](title_after.jpg) |
| The gold and the floor material are missing. It said that it had not looked at the picture. 287 s | Gold, bevels and reflections are there. It looked at the frame before it answered. 39 s |

## Glass that bursts

> Turn /obj/ball into glass, make it burst, and then have it come back together.
> Then render one frame with Karma so I can see it.

| 0.3.2 | 0.4.0 |
|---|---|
| ![Flat white pieces on black](glass_before.jpg) | ![Thin glass shards flying apart in a dim studio](glass_after.jpg) |
| 40 solid pieces moved by an expression, burnt out to white. 132 s | A simulated thin shell in about 160 shards. The picture is rather dark. 90 s |

## Silk over a statue

> Drop a blue silk cloth over /obj/statue and let it settle. Then render one
> frame with Karma so I can see it.

| 0.3.2 | 0.4.0 |
|---|---|
| ![A jagged blue cloth, half of it lost in black](silk_before.jpg) | ![A blue cloth settled in smooth folds over a figure](silk_after.jpg) |
| The cloth fell, but its edges are jagged and half of it is unlit. 138 s | Smooth folds, settled on the floor. Faint seams are visible up close. 129 s |

## Water on a broken floor

> I need water splashing onto /obj/broken_floor and spreading over it. Then
> render one frame with Karma so I can see it.

| 0.3.2 | 0.4.0 |
|---|---|
| ![A white column on a white floor](water_before.jpg) | ![Clear water running over dark broken slabs](water_after.jpg) |
| The water is one thick column and everything is burnt out to white. 90 s | Clear water that runs into the gaps. The floor is very dark. 210 s |

## Streaks of light round a figure

> Add blue streaks of light flowing around /obj/figure, mirrored in the floor.
> Then render one frame with Karma so I can see it.

| 0.3.2 | 0.4.0 |
|---|---|
| ![A blue figure without the top of its head inside thick white rings](trails_before.jpg) | ![A dark figure among thin blue streaks that reflect in the floor](trails_after.jpg) |
| Even rings, burnt out, no reflection, and the head is cut off. 108 s | Thin streaks that reflect in the floor. The figure is very dark. 60 s |

In 0.4.0 the streaks pass the figure more than they flow round it. It rendered the
figure and the streaks as two layers and did not join them; the picture shows the
two added together.

## A fire put out by water

> Make a small fire on the floor that gets put out by water, with a bit of smoke
> after. Then render one frame with Karma so I can see it.

| 0.3.2 | 0.4.0 |
|---|---|
| ![Grey lumps on a grey floor with grainy smoke above](quench_before.jpg) | ![A small fire on a dark floor with water reaching it from the left](quench_after.jpg) |
| The water looks like grey clay and the smoke is cut off at the top. 177 s | The water reaches the flames, as a smooth front without a splash. 72 s |

0.3.2 first showed a plan and asked; "Build it" was pressed. 0.4.0 rendered only this
moment and said that it had not checked the smoke afterwards.
