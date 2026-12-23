"""Scenes the look rig has been broken with, and what it has to say of each.

Every scene is a few lines of Python run in Houdini after HELPERS. A case
is (name, scene, arguments, what the reply must hold). real_look.Corpus
runs each case as written, then the same scene moved and turned as a whole
(with the camera's side turned with it), and wants the same answer: nothing
the rig says may hang on where in the world a scene stands or which way it
faces.

What a case pins is what was measured (how much sun and sky reach the
subject, what is in the way, what is over the camera, what holds the
subject up), by path. The rig does not say what a thing is (a room, a sky
dome, clothes, water, land, a thing that moves): the cases that name those
to it do so with `lighting`, `subject`, `ignore`, `ground` and `hold_path`,
as a caller would.

The subjects are not all boxes along the world's axes, seen from 25
degrees, at the world's floor: a shot worked out from a box would pass
those and fail a barrel, a three-quarter view and a scene on a hill.
"""

HELPERS = '''
import math
obj = hou.node('/obj')
def box(name, size, at):
    node = obj.createNode('geo', name); node.parmTuple('t').set(at)
    node.createNode('box').parmTuple('size').set(size)
    return node
def grid(name, size, y=0.0):
    node = obj.createNode('geo', name); node.parm('ty').set(y)
    node.createNode('grid').parmTuple('size').set(size)
    return node
def ball(name, radius, at=(0, 0, 0)):
    node = obj.createNode('geo', name); node.parmTuple('t').set(at)
    sphere = node.createNode('sphere'); sphere.parm('type').set('poly'); sphere.parm('freq').set(6)
    sphere.parmTuple('rad').set((radius, radius, radius))
    return node
def hills(name='land'):
    node = obj.createNode('geo', name)
    flat = node.createNode('grid'); flat.parmTuple('size').set((1000, 1000))
    flat.parm('rows').set(120); flat.parm('cols').set(120)
    lift = node.createNode('attribwrangle'); lift.setInput(0, flat)
    lift.parm('snippet').set('@P.y = 100 + 100 * sin(@P.x * 0.004) * cos(@P.z * 0.003);')
    lift.setDisplayFlag(True); lift.setRenderFlag(True)
    return node
def person(at=(0, 0.9, 0)):
    return box('person', (0.5, 1.8, 0.3), at)
def tube(name, radius, height, sides, at=(0, 0, 0)):
    node = obj.createNode('geo', name); node.parmTuple('t').set(at)
    made = node.createNode('tube'); made.parm('type').set('poly'); made.parm('cap').set(True)
    made.parmTuple('rad').set((radius, radius)); made.parm('height').set(height)
    made.parm('cols').set(sides)
    return node
def ring(name, radius, thick, at=(0, 0, 0)):
    node = obj.createNode('geo', name); node.parmTuple('t').set(at)
    made = node.createNode('torus'); made.parmTuple('rad').set((radius, thick))
    made.parm('rows').set(36); made.parm('cols').set(16)
    return node
def sofa(name='sofa'):
    node = obj.createNode('geo', name)
    long_ = node.createNode('box'); long_.parmTuple('size').set((2.4, 0.8, 0.9))
    long_.parmTuple('t').set((0, 0.4, 0))
    short = node.createNode('box'); short.parmTuple('size').set((0.9, 0.8, 1.6))
    short.parmTuple('t').set((0.75, 0.4, 1.25))
    both = node.createNode('merge'); both.setInput(0, long_); both.setInput(1, short)
    both.setDisplayFlag(True); both.setRenderFlag(True)
    return node
def toy(name, kind):
    node = obj.createNode('geo', name)
    node.createNode(kind)
    return node
def frames(first, last):
    hou.playbar.setFrameRange(first, last); hou.playbar.setPlaybackRange(first, last)
'''

# Moves and turns the whole scene: every object that has no parent yet is
# parented to one null, which is not shown and so is no scenery itself.
PLACE = '''
world = hou.node('/obj').createNode('null', 'world_at')
world.setDisplayFlag(False)
world.parmTuple('t').set({move}); world.parm('ry').set({turn})
for node in hou.node('/obj').children():
    if node != world and not node.inputs():
        node.setInput(0, world)
'''

ALL = "9 of 9 points of the subject"
NONE = "0 of 9 points of the subject"
ON = "a surface in the scene: "
NOTHING = "nothing: there is nothing under it"
LAND = "itself: it was named as the ground"

OPEN = "person(); grid('ground', (200, 200))\n"
HALL = "person(); box('room', (10, 3, 10), (0, 1.5, 0))\n"
YARD = ("person(); grid('ground', (200, 200))\n"
        "box('north', (12.4, {h}, 0.2), (0, {h} / 2.0, -6.1)); box('south', (12.4, {h}, 0.2), (0, {h} / 2.0, 6.1))\n"
        "box('east', (0.2, {h}, 12.4), (6.1, {h} / 2.0, 0)); box('west', (0.2, {h}, 12.4), (-6.1, {h} / 2.0, 0))\n")
DOME = "person(); grid('ground', (200, 200)); ball('backdrop', 45)\n"
JACKET = ("box('body', (0.5, 1.8, 0.3), (0, 0.9, 0)); box('jacket', (0.7, 0.9, 0.5), (0, 1.1, 0))\n"
          "grid('ground', (40, 40))\n")
CASE = ("box('statue', (1, 2, 1), (0, 1, 0)); grid('ground', (100, 100))\n"
        "box('glass', (2, 3, 2), (0, 1.5, 0))\n")
LAKE = "hills(); grid('lake', (1000, 1000), 100)\n"
PARTY = ("person(); box('room', (8, 2.7, 8), (0, 1.35, 0))\n"
         "for i in range(14):\n"
         "    box('guest%d' % i, (0.5, 1.75, 0.3),\n"
         "        (round(2.0 * math.sin(i * 0.449), 3), 0.875, round(2.0 * math.cos(i * 0.449), 3)))\n")

FIELD = "grid('ground', (60, 60))\n"
CAR = (FIELD + "frames(1, 48)\n"
       "box('car', (4, 1.4, 1.8), (0, 0.7, 0)).parm('tx').setExpression('($F - 1) * 0.5')\n")

# What a case may pin: shot, lighting, stands, ground_added, sun, shaded_by,
# in_the_way, over (paths, nearest first), altitude, sky (percent, to within
# one), nearer (the camera came in among what hides the subject), indoors
# (the reply says it does not decide that), size (subject_size_m), moving
# (a path was held), animated (the reply says it changes with time and was
# not looked at), land_asked (the reply asks whether it is land).
CASES = [
    # In the open: the sun and the whole sky reach the subject.
    ("open", OPEN, {"subject": "/obj/person"},
     {"shot": "medium", "lighting": "afternoon", "stands": ON + "/obj/ground",
      "ground_added": False, "sun": ALL, "shaded_by": None, "in_the_way": None, "over": [],
      "altitude": 28.0, "sky": 100, "nearer": False, "indoors": False}),
    # A closed shell round the subject. The sun asked for by the shot stays.
    ("shell", HALL, {"subject": "/obj/person"},
     {"lighting": "afternoon", "stands": ON + "/obj/room", "ground_added": False, "sun": NONE,
      "shaded_by": ["/obj/room"], "over": ["/obj/room"], "altitude": 28.0, "sky": 0,
      "indoors": True}),
    # The caller says it is a room.
    ("shell, studio asked", HALL, {"subject": "/obj/person", "lighting": "studio"},
     {"lamps_cut": False, "lighting": "studio", "stands": ON + "/obj/room", "sun": None, "over": ["/obj/room"],
      "sky": 0, "indoors": False}),
    # The caller says to look through it: the shell held the subject up.
    ("shell, ignored", HALL, {"subject": "/obj/person", "ignore": "/obj/room"},
     {"lighting": "afternoon", "stands": NOTHING, "ground_added": True, "sun": ALL,
      "shaded_by": None, "over": [], "sky": 100, "indoors": False}),
    # Walls round a yard, on each side of the height a 28 degree sun clears.
    ("yard, low walls", YARD.format(h=2.0), {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": ALL, "altitude": 28.0, "indoors": False, "over": []}),
    ("yard, high walls", YARD.format(h=6.0), {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": ALL, "altitude": 50.0, "shaded_by": None, "sky": 39,
      "indoors": False, "over": []}),
    # Walls no sun gets over: it stays as asked, and the reply gives the numbers.
    ("yard, walls too high", YARD.format(h=40.0), {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": NONE, "altitude": 28.0, "indoors": True, "over": []}),
    ("alley", "person(); grid('ground', (200, 200))\n"
              "box('wall_a', (0.3, 9, 60), (-1.4, 4.5, 0)); box('wall_b', (0.3, 9, 60), (1.4, 4.5, 0))\n",
     {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": NONE, "altitude": 28.0, "sky": 9, "indoors": True,
      "stands": ON + "/obj/ground", "over": [], "nearer": False}),
    ("under a tree", "person(); grid('ground', (200, 200)); box('trunk', (0.4, 4, 0.4), (1, 2, -0.5))\n"
                     "ball('crown', 3, (1, 5.5, -0.5))\n",
     {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": ALL, "altitude": 28.0, "shaded_by": None,
      "indoors": False}),
    ("on a rock under a deck", "grid('ground', (200, 200)); person((0, 4.9, 0))\n"
                               "box('rock', (3, 4, 3), (0, 2, 0)); box('deck', (14, 1, 80), (0, 7.5, 0))\n",
     {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": "8 of 9 points of the subject", "altitude": 12.0,
      "stands": ON + "/obj/rock",
      "over": ["/obj/deck"], "in_the_way": ["/obj/rock"], "indoors": False}),
    # A sphere round it all: shut out until the caller says what it is.
    ("sphere round it all", DOME, {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": NONE, "shaded_by": ["/obj/backdrop"], "sky": 0,
      "stands": ON + "/obj/ground", "over": ["/obj/backdrop"], "indoors": True}),
    ("sphere round it all, ignored", DOME, {"subject": "/obj/person", "ignore": "/obj/backdrop"},
     {"lighting": "afternoon", "sun": ALL, "shaded_by": None, "sky": 100, "over": [],
      "stands": ON + "/obj/ground", "altitude": 28.0, "indoors": False}),
    # Something worn: in the way when the body is named alone.
    ("body in a jacket", JACKET, {"subject": "/obj/body"},
     {"lighting": "afternoon", "in_the_way": ["/obj/jacket"], "shaded_by": ["/obj/jacket"],
      "stands": ON + "/obj/ground", "over": []}),
    ("body and jacket named", JACKET, {"subject": "/obj/body /obj/jacket"},
     {"lighting": "afternoon", "in_the_way": None, "shaded_by": None, "sun": ALL, "sky": 100,
      "stands": ON + "/obj/ground", "indoors": False}),
    ("body, jacket ignored", JACKET, {"subject": "/obj/body", "ignore": "/obj/jacket"},
     {"lighting": "afternoon", "in_the_way": None, "shaded_by": None, "sun": ALL, "sky": 100}),
    # Glass round a statue.
    ("statue in a case", CASE, {"subject": "/obj/statue"},
     {"in_the_way": ["/obj/glass"], "shaded_by": ["/obj/glass"], "sun": NONE,
      "stands": ON + "/obj/ground"}),
    ("statue, case ignored", CASE, {"subject": "/obj/statue", "ignore": "/obj/glass"},
     {"in_the_way": None, "shaded_by": None, "sun": ALL, "sky": 100, "stands": ON + "/obj/ground"}),
    # A tower up through a canopy.
    ("tower through a canopy", "box('tower', (6, 60, 6), (0, 30, 0)); grid('ground', (600, 600))\n"
                               "grid('canopy', (400, 400), 6)\n",
     {"subject": "/obj/tower"},
     {"shot": "huge", "lighting": "afternoon", "in_the_way": ["/obj/canopy"],
      "over": ["/obj/canopy"], "sun": ALL, "stands": ON + "/obj/ground"}),
    # People a metre apart all round.
    ("in a crowd", "grid('ground', (100, 100))\n"
                   "for i in range(-4, 5):\n"
                   "    for j in range(-4, 5):\n"
                   "        box('hero' if (i, j) == (0, 0) else 'extra_%d_%d' % (i + 4, j + 4),\n"
                   "            (0.5, 1.8, 0.3), (i, 0.9, j))\n",
     {"subject": "/obj/hero"},
     {"lighting": "afternoon", "stands": ON + "/obj/ground", "over": [], "nearer": True}),
    ("a party in a room", PARTY, {"subject": "/obj/person"},
     {"lighting": "afternoon", "stands": ON + "/obj/room", "sun": NONE, "sky": 0,
      "over": ["/obj/room"], "nearer": True, "indoors": True,
      "shaded_by": ["/obj/room", "/obj/guest13"]}),      # each thing in the way, most first
    ("a party in a room, studio asked", PARTY, {"subject": "/obj/person", "lighting": "studio"},
     {"lighting": "studio", "stands": ON + "/obj/room", "over": ["/obj/room"], "nearer": True}),
    ("statue on a plinth in a hall",
     "box('hall', (12, 5.5, 12), (0, 2.75, 0)); box('plinth', (1.2, 3, 1.2), (0, 1.5, 0))\n"
     "box('statue', (0.8, 2, 0.8), (0, 4, 0))\n",
     {"subject": "/obj/statue"},
     {"stands": ON + "/obj/plinth", "over": ["/obj/hall"], "shaded_by": ["/obj/hall"],
      "sun": NONE, "indoors": True}),
    # Small things: a studio by the shot, and a ground that meets the base.
    ("a coin", "box('coin', (0.03, 0.002, 0.03), (0, 0.001, 0))\n", {"subject": "/obj/coin"},
     {"shot": "macro", "lighting": "studio", "stands": NOTHING, "ground_added": True, "sky": 100}),
    ("a chair in a small room",
     "box('room', (3.6, 2.6, 4), (0, 1.3, 0)); box('chair', (1.4, 0.9, 0.8), (0, 0.45, 0))\n",
     {"subject": "/obj/chair"},
     {"shot": "product", "lighting": "studio", "stands": ON + "/obj/room", "ground_added": False,
      "over": ["/obj/room"], "nearer": True}),
    # Buildings and land.
    ("a warehouse on a wide ground",
     "box('warehouse', (60, 8, 60), (0, 4, 0)); grid('ground', (600, 600))\n",
     {"subject": "/obj/warehouse"},
     {"stands": ON + "/obj/ground", "ground_added": False, "sun": ALL, "over": []}),
    ("a flat-roofed house alone", "box('house', (20, 3, 20), (0, 1.5, 0))\n",
     {"subject": "/obj/house"}, {"stands": NOTHING, "ground_added": True, "sun": ALL}),
    ("a person on hills", "hills(); person((60, 100 + 100 * math.sin(0.24) * math.cos(0.12) + 0.9, 40))\n",
     {"subject": "/obj/person"},
     {"shot": "medium", "lighting": "afternoon", "stands": ON + "/obj/land",
      "ground_added": False, "sun": ALL, "over": []}),
    # Land named with nothing said is a thing, framed whole from outside.
    ("hills, not said to be land", "hills()\n", {"subject": "/obj/land"},
     {"shot": "establishing", "stands": NOTHING, "ground_added": True, "land_asked": True}),
    ("hills named", "hills()\n", {"subject": "/obj/land", "ground": "subject"},
     {"shot": "establishing", "stands": LAND, "ground_added": False,
      "over": []}),
    # Water over land. Named land is stood on, under the plane; the caller
    # who knows the plane is water names the water.
    ("land under a lake, land named", LAKE,
     {"subject": "/obj/land", "view_from": -90.0, "ground": "subject"},
     {"stands": LAND, "over": ["/obj/lake"], "ground_added": False}),
    ("land under a lake, lake named", LAKE,
     {"subject": "/obj/lake", "view_from": -90.0, "ground": "subject"},
     {"stands": LAND, "over": [], "ground_added": False}),
    ("land with a canopy and a cloud over it",
     "hills(); grid('canopy', (1000, 1000), 230); box('cloud', (700, 20, 700), (0, 600, 0))\n",
     {"subject": "/obj/land", "ground": "subject"},
     {"stands": LAND, "over": ["/obj/canopy", "/obj/cloud"]}),
    # Round things, and things with three, five and twelve sides: no one
    # rectangle lies round them, and no side of theirs is "the front".
    ("a barrel", FIELD + "tube('barrel', 0.3, 0.9, 24, (0, 0.45, 0))\n", {"subject": "/obj/barrel"},
     {"shot": "product", "stands": ON + "/obj/ground", "size": [0.595, 0.9, 0.595]}),
    ("a round table", FIELD + "tube('table', 0.8, 0.75, 32, (0, 0.375, 0))\n",
     {"subject": "/obj/table"}, {"shot": "medium", "stands": ON + "/obj/ground"}),
    ("a twelve-sided drum", FIELD + "tube('drum', 0.5, 1.0, 12, (0, 0.5, 0))\n",
     {"subject": "/obj/drum", "view_from": 45.0}, {"stands": ON + "/obj/ground"}),
    ("a three-sided column", FIELD + "tube('column', 0.6, 3.0, 3, (0, 1.5, 0))\n",
     {"subject": "/obj/column"}, {"shot": "medium", "stands": ON + "/obj/ground"}),
    ("a five-sided kiosk", FIELD + "tube('kiosk', 1.5, 2.5, 5, (0, 1.25, 0))\n",
     {"subject": "/obj/kiosk", "view_from": -60.0}, {"stands": ON + "/obj/ground"}),
    ("a six-sided table", FIELD + "tube('hex', 0.7, 0.75, 6, (0, 0.375, 0))\n",
     {"subject": "/obj/hex", "view_from": 0.0}, {"stands": ON + "/obj/ground"}),
    ("a ring", FIELD + "ring('ring', 1.2, 0.25, (0, 0.25, 0))\n", {"subject": "/obj/ring"},
     {"stands": ON + "/obj/ground", "size": [2.844, 0.5, 2.844]}),
    ("a ball", FIELD + "ball('ball', 0.5, (0, 0.5, 0))\n", {"subject": "/obj/ball"},
     {"shot": "product", "stands": ON + "/obj/ground"}),
    ("a ball alone", "ball('ball', 0.5, (0, 0.5, 0))\n", {"subject": "/obj/ball"},
     {"stands": NOTHING, "ground_added": True}),
    # Not a box: an L seen from above, a wall, two things named together.
    ("a corner sofa", FIELD + "sofa()\n", {"subject": "/obj/sofa"},
     {"shot": "medium", "stands": ON + "/obj/ground"}),
    ("a wall", FIELD + "box('wall', (8, 2.5, 0.2), (0, 1.25, 0))\n",
     {"subject": "/obj/wall", "view_from": 70.0},
     {"stands": ON + "/obj/ground", "size": [8.0, 2.5, 0.2]}),
    ("two things named", FIELD + "box('a', (1, 1, 1), (-2, 0.5, 0.5)); box('b', (0.6, 1.6, 0.6), (1.5, 0.8, -1))\n",
     {"subject": "/obj/a /obj/b"}, {"stands": ON + "/obj/ground", "size": [4.819, 1.6, 1.275]}),
    # Other sides than 25 degrees: square on, three-quarter, from behind.
    ("a person, three-quarter view", OPEN, {"subject": "/obj/person", "view_from": 45.0},
     {"shot": "medium", "sun": ALL, "side": "left"}),
    ("a person, the other three-quarter view", OPEN, {"subject": "/obj/person", "view_from": -45.0},
     {"sun": ALL, "side": "left"}),
    ("a person, square on", OPEN, {"subject": "/obj/person", "view_from": 0.0},
     {"sun": ALL, "side": "left"}),
    ("a person, from the side", OPEN, {"subject": "/obj/person", "view_from": 90.0},
     {"sun": ALL, "side": "left"}),
    ("a person, from behind", OPEN, {"subject": "/obj/person", "view_from": -155.0},
     {"sun": ALL, "side": "left"}),
    ("a chair in a small room, three-quarter view",
     "box('room', (3.6, 2.6, 4), (0, 1.3, 0)); box('chair', (1.4, 0.9, 0.8), (0, 0.45, 0))\n",
     {"subject": "/obj/chair", "view_from": 45.0},
     {"shot": "product", "lighting": "studio", "stands": ON + "/obj/room", "nearer": True}),
    ("golden hour in a yard", YARD.format(h=2.0),
     {"subject": "/obj/person", "lighting": "golden_hour", "view_from": 100.0},
     {"lighting": "golden_hour"}),
    # A wall round the person that shades the lower half of them from the
    # sun asked for: under half of them is lit, so a higher sun is taken.
    ("a person in a low round wall",
     OPEN + "tube('wall', 3.0, 2.75, 48, (0, 1.375, 0)).children()[0].parm('cap').set(False)\n",
     {"subject": "/obj/person"},
     {"altitude": 50.0, "sun": ALL, "side": "left", "nearer": True, "indoors": False,
      "stands": ON + "/obj/ground"}),
    # Shapes nobody drew with a ruler.
    ("a pig's head alone", "toy('pig', 'testgeometry_pighead')\n", {"subject": "/obj/pig"},
     {"shot": "medium", "stands": NOTHING, "ground_added": True, "sun": ALL, "sky": 100,
      "size": [2.044, 1.901, 1.914]}),
    ("a rubber toy alone", "toy('toy', 'testgeometry_rubbertoy')\n",
     {"subject": "/obj/toy", "view_from": -60.0},
     {"shot": "medium", "stands": NOTHING, "ground_added": True, "size": [1.786, 1.652, 1.755]}),
    # A floor or a small set said to be the ground: the camera looks at the
    # very surface it stands on, which is not in its own way.
    ("a floor named as the ground", "grid('floor', (20, 20))\n",
     {"subject": "/obj/floor", "ground": "subject"},
     {"shot": "environment", "stands": LAND, "ground_added": False, "size": [20.0, 0.0, 20.0]}),
    ("a small set named as the ground", "grid('floor', (8, 6)); box('crate', (1, 1, 1), (2.5, 0.5, -1.5))\n",
     {"subject": "/obj/floor /obj/crate", "ground": "subject"},
     {"stands": LAND, "ground_added": False, "size": [8.0, 1.0, 6.0]}),
    # Round and long: its outline is the true one however it is turned.
    ("a blimp", FIELD + "ball('blimp', 1.0, (0, 5, 0)).parmTuple('s').set((6, 0.8, 1.2))\n",
     {"subject": "/obj/blimp"}, {"size": [11.998, 1.591, 2.4], "ground_added": False}),
    # Held up only where it is looked for under it: at the middle and half
    # way out, counted from the side the camera is on.
    ("a block on four pads",
     "box('block', (2, 1, 2), (0, 0.5, 0))\n"
     "for i, (x, z) in enumerate(((0.5, 0.182), (0.182, -0.5), (-0.5, -0.182), (-0.182, 0.5))):\n"
     "    box('pad%d' % i, (0.2, 0.1, 0.2), (x, -0.05, z))\n",
     {"subject": "/obj/block"}, {"stands": "a surface in the scene", "ground_added": False}),
    # A high wall on the side the key was asked from: the side stays as asked.
    ("a wall on the side the sun was asked from",
     OPEN + "box('wall', (0.3, 40, 60), (4, 20, 0))\n",
     {"subject": "/obj/person", "sun_side": "right"},
     {"side": "right", "altitude": 28.0, "sun": NONE, "shaded_by": ["/obj/wall"], "indoors": True}),
    ("a chair in a small room, studio asked",
     "box('chair', (1.4, 0.9, 0.8), (0, 0.45, 0)); box('room', (3.6, 2.6, 4), (0, 1.3, 0))\n",
     {"subject": "/obj/chair", "lighting": "studio"}, {"lamps_cut": True, "nearer": True}),
    ("a keyframed car, hold_path said as text", CAR, {"subject": "/obj/car", "hold_path": "false"},
     {"moving": False, "animated": True}),
    ("a keyframed car, hold_path said yes as text", CAR, {"subject": "/obj/car", "hold_path": "true"},
     {"moving": True, "animated": False}),
    # Things that move. Nothing is looked at over time unless the caller
    # says the subject moves; then its whole path is held.
    ("a keyframed car, as it stands", CAR, {"subject": "/obj/car"},
     {"moving": False, "animated": True, "size": [4.0, 1.4, 1.8]}),
    ("a keyframed car, its path held", CAR, {"subject": "/obj/car", "hold_path": True},
     {"moving": True, "animated": False, "size": [4.0, 1.4, 1.8], "stands": ON + "/obj/ground"}),
    ("a car across the view, its path held", CAR,
     {"subject": "/obj/car", "hold_path": True, "view_from": 115.0}, {"moving": True}),
    ("a turntable", FIELD + "frames(1, 48); box('pot', (0.5, 0.4, 0.3), (0, 0.2, 0))"
                    ".parm('ry').setExpression('$F * 7.5')\n",
     {"subject": "/obj/pot", "hold_path": True}, {"moving": False, "shot": "product"}),
]

# How the same scene is stood elsewhere: (metres moved, degrees turned).
# Up and down too: nothing may hang on where the world's floor is.
PLACES = [((1.0, 0.0, 0.0), 0.0), ((137.3, 0.0, -48.6), 0.0), ((0.0, 0.0, 0.0), 5.0),
          ((0.0, 0.0, 0.0), 10.0), ((0.0, 0.0, 0.0), 20.0), ((-212.5, 0.0, 77.0), 160.0),
          ((0.0, 37.5, 0.0), 0.0), ((0.0, 0.0, 0.0), 33.0), ((0.0, 0.0, 0.0), 45.0),
          ((0.0, 0.0, 0.0), 90.0), ((3.2, -12.0, -7.7), 123.0), ((0.0, 0.0, 0.0), 270.0),
          ((2000.0, 300.0, -1500.0), 61.0)]

CEILING = 5.0       # seconds a case may take, there and back
