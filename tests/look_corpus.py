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
dome, clothes, water): the cases that name those to it do so with
`lighting`, `subject` and `ignore`, as a caller would.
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
FLOOR = "nothing: it is at the world's floor"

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

# What a case may pin: shot, lighting, stands, ground_added, sun, shaded_by,
# in_the_way, over (paths, nearest first), altitude, sky (percent, to within
# one), nearer (the camera came in among what hides the subject), indoors
# (the reply says it does not decide that).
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
     {"lighting": "studio", "stands": ON + "/obj/room", "sun": None, "over": ["/obj/room"],
      "sky": 0, "indoors": False}),
    # The caller says to look through it: the shell held the subject up.
    ("shell, ignored", HALL, {"subject": "/obj/person", "ignore": "/obj/room"},
     {"lighting": "afternoon", "stands": FLOOR, "ground_added": True, "sun": ALL,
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
      "stands": ON + "/obj/ground", "over": [], "nearer": True}),
    ("under a tree", "person(); grid('ground', (200, 200)); box('trunk', (0.4, 4, 0.4), (1, 2, -0.5))\n"
                     "ball('crown', 3, (1, 5.5, -0.5))\n",
     {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": ALL, "altitude": 28.0, "shaded_by": None,
      "indoors": False}),
    ("on a rock under a deck", "grid('ground', (200, 200)); person((0, 4.9, 0))\n"
                               "box('rock', (3, 4, 3), (0, 2, 0)); box('deck', (14, 1, 80), (0, 7.5, 0))\n",
     {"subject": "/obj/person"},
     {"lighting": "afternoon", "sun": ALL, "altitude": 12.0, "stands": ON + "/obj/rock",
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
      "over": ["/obj/room"], "nearer": True, "indoors": True}),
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
     {"shot": "macro", "lighting": "studio", "stands": FLOOR, "ground_added": True, "sky": 100}),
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
     {"subject": "/obj/house"}, {"stands": FLOOR, "ground_added": True, "sun": ALL}),
    ("a person on hills", "hills(); person((60, 100 + 100 * math.sin(0.24) * math.cos(0.12) + 0.9, 40))\n",
     {"subject": "/obj/person"},
     {"shot": "medium", "lighting": "afternoon", "stands": ON + "/obj/land",
      "ground_added": False, "sun": ALL, "over": []}),
    ("hills named", "hills()\n", {"subject": "/obj/land"},
     {"shot": "establishing", "stands": "itself: it is the ground", "ground_added": False,
      "over": []}),
    # Water over land. Named land is stood on, under the plane; the caller
    # who knows the plane is water names the water.
    ("land under a lake, land named", LAKE, {"subject": "/obj/land", "view_from": -90.0},
     {"stands": "itself: it is the ground", "over": ["/obj/lake"], "ground_added": False}),
    ("land under a lake, lake named", LAKE, {"subject": "/obj/lake", "view_from": -90.0},
     {"stands": "itself: it is the ground", "over": [], "ground_added": False}),
    ("land with a canopy and a cloud over it",
     "hills(); grid('canopy', (1000, 1000), 230); box('cloud', (700, 20, 700), (0, 600, 0))\n",
     {"subject": "/obj/land"},
     {"stands": "itself: it is the ground", "over": ["/obj/canopy", "/obj/cloud"]}),
]

# How the same scene is stood elsewhere: (metres moved, degrees turned).
PLACES = [((1.0, 0.0, 0.0), 0.0), ((137.3, 0.0, -48.6), 0.0), ((0.0, 0.0, 0.0), 5.0),
          ((0.0, 0.0, 0.0), 10.0), ((0.0, 0.0, 0.0), 20.0), ((-212.5, 0.0, 77.0), 160.0)]

CEILING = 5.0       # seconds a case may take, there and back
