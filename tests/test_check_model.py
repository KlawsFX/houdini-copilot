"""check_model measures a model and says what to fix, worst first. It is a
read-only tool shown in every mode. No Houdini: the measurements are run on
small hand-made arrays (when numpy is installed; Houdini always has it, and
`hython -m unittest tests.test_check_model` runs them all), and the tool is
called through a fake bridge.

    .venv/Scripts/python.exe -m unittest tests.test_check_model -v
"""

from __future__ import annotations

import asyncio
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tools" / "mcp"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import policy  # noqa: E402
from houdini_copilot_bridge import model_check  # noqa: E402

try:
    import numpy  # noqa: F401
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False

TOOL = "mcp__houdini__check_model"

# Houdini's own box: its points and the point order of its six faces.
BOX_P = [(-.5, -.5, -.5), (.5, -.5, -.5), (.5, -.5, .5), (-.5, -.5, .5),
         (-.5, .5, -.5), (.5, .5, -.5), (.5, .5, .5), (-.5, .5, .5)]
BOX_F = [[1, 5, 4, 0], [2, 6, 5, 1], [3, 7, 6, 2], [0, 4, 7, 3],
         [2, 1, 0, 3], [5, 6, 7, 4]]


def arrays(faces, closed=None):
    """Per-vertex point, prim, index and closed-polygon flag."""
    vpt, vpr, vvi, vpoly = [], [], [], []
    for prim, face in enumerate(faces):
        for index, point in enumerate(face):
            vpt.append(point)
            vpr.append(prim)
            vvi.append(index)
            vpoly.append(1 if closed is None or closed[prim] else 0)
    return vpt, vpr, vvi, vpoly


def boxes(first, second, size=1.0):
    """Two of Houdini's boxes, the second moved (and scaled)."""
    moved = [tuple(c * size + o for c, o in zip(p, second)) for p in BOX_P]
    placed = [tuple(c + o for c, o in zip(p, first)) for p in BOX_P]
    return placed + moved, BOX_F + [[i + 8 for i in f] for f in BOX_F]


def fracture(report):
    return model_check.fracture(report)


def check(points, faces, **kwargs):
    report = model_check.analyze(points, *arrays(faces, kwargs.pop("closed", None)),
                                 **kwargs)
    report["issues"] = model_check.issues(report)
    return report


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed (Houdini has it)")
class Measurements(unittest.TestCase):
    def test_a_closed_box(self):
        r = check(BOX_P, BOX_F)
        self.assertEqual((r["polys"], r["quads"], r["tris"], r["ngons"]), (6, 6, 0, 0))
        self.assertEqual((r["edges"], r["open_edges"], r["closed"]), (12, 0, True))
        self.assertEqual((r["nonmanifold_edges"], r["inside_out"],
                          r["inconsistent_winding"], r["pieces"]), (0, 0, 0, 1))
        self.assertEqual((r["hard_edges"], r["hard_edge_share"]), (12, 1.0))
        self.assertEqual((r["degenerate_prims"], r["duplicate_points"],
                          r["unused_points"]), (0, 0, 0))
        self.assertIsNone(r["uv_flipped"])

    def test_a_box_without_one_face_is_open(self):
        r = check(BOX_P, BOX_F[:5])
        self.assertEqual((r["open_edges"], r["closed"], r["inside_out"]), (4, False, 0))
        self.assertTrue(r["issues"][0].startswith("4 open edges"))
        self.assertIn("polyfill", r["issues"][0])
        self.assertLessEqual(len(r["examples"]["open_edges"]), model_check.EXAMPLES)

    def test_a_reversed_box_is_inside_out(self):
        r = check(BOX_P, [face[::-1] for face in BOX_F])
        self.assertEqual((r["inside_out"], r["inconsistent_winding"]), (1, 0))
        self.assertTrue(r["issues"][0].startswith("1 closed piece inside out"))

    def test_one_flipped_face_is_inconsistent_winding(self):
        faces = [BOX_F[0][::-1]] + BOX_F[1:]
        r = check(BOX_P, faces)
        self.assertEqual(r["inconsistent_winding"], 4)
        self.assertEqual(r["examples"]["inconsistent_winding"][:1], [0])

    def test_two_duplicated_points_and_two_unused_ones(self):
        points = BOX_P + [BOX_P[1], BOX_P[2], (9, 9, 9), (8, 8, 8)]
        faces = [list(f) for f in BOX_F]
        faces[1] = [9, 6, 5, 8]      # its own copies of points 1 and 2
        r = check(points, faces)
        self.assertEqual(r["duplicate_points"], 2)
        self.assertEqual(r["unused_points"], 2)
        self.assertEqual(sorted(r["examples"]["unused_points"]), [10, 11])
        self.assertGreater(r["open_edges"], 0)

    def test_three_faces_on_one_edge_are_non_manifold(self):
        points = [(0, 0, 0), (0, 1, 0), (1, 0, 0), (1, 1, 0), (-1, 0, 0),
                  (-1, 1, 0), (0, 0, 1), (0, 1, 1)]
        r = check(points, [[0, 1, 3, 2], [0, 4, 5, 1], [0, 1, 7, 6]])
        self.assertEqual(r["nonmanifold_edges"], 1)
        self.assertTrue(r["issues"][0].startswith("1 non-manifold edge:"))

    def test_degenerate_faces(self):
        points = BOX_P + [(3, 0, 0), (4, 0, 0), (5, 0, 0)]
        r = check(points, BOX_F + [[8, 9, 10], [8, 9, 9]])
        self.assertEqual(r["degenerate_prims"], 2)   # zero area, two points
        self.assertEqual(sorted(r["examples"]["degenerate_prims"]), [6, 7])

    def test_ngons_and_curves(self):
        points = [(0, 0, 0), (1, 0, 0), (2, 0, 1), (1, 0, 2), (0, 0, 2)]
        r = check(points, [[0, 1, 2, 3, 4], [0, 1]], closed=[1, 0])
        self.assertEqual((r["polys"], r["ngons"], r["open_edges"]), (1, 1, 5))

    def test_uvs_flipped_zero_and_outside(self):
        faces = [[0, 1, 2, 3], [4, 5, 6, 7]]
        points = [(0, 0, 0), (0, 0, 1), (1, 0, 1), (1, 0, 0)] * 2
        uv = [(0, 0), (0, .5), (.5, .5), (.5, 0),          # Houdini's winding
              (2, 2), (3, 2), (3, 3), (2, 3)]              # mirrored, outside
        r = check(points, faces, uv=uv)
        self.assertEqual((r["uv_flipped"], r["uv_zero"]), (1, 0))
        self.assertAlmostEqual(r["uv_outside"], 0.8)
        r = check(points, faces, uv=[(0, 0)] * 8)
        self.assertEqual(r["uv_zero"], 2)
        self.assertEqual((r["uv_density_spread"], r["uv_stretched"], r["uv_overlap"]),
                         (None, None, None))

    def test_how_evenly_uvs_spread_a_texture(self):
        # A strip of ten unit squares, each drawn as it is: even, unstretched, apart.
        points = [(x, 0, z) for x in range(11) for z in (0, 1)]
        faces = [[2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2] for i in range(10)]
        true = [[(i * 0.1, 0.0), (i * 0.1, 0.1), (i * 0.1 + 0.1, 0.1), (i * 0.1 + 0.1, 0.0)]
                for i in range(10)]

        def measured(squares):
            r = check(points, faces, uv=[corner for square in squares for corner in square])
            return r["uv_density_spread"], r["uv_stretched"], r["uv_overlap"], r["issues"]

        self.assertEqual(measured(true)[:3], (1.0, 0.0, 0.0))
        self.assertFalse([said for said in measured(true)[3] if "UV" in said or "texture" in said])
        # Half of them get a quarter of the texture each way.
        some = [[(u / 4.0, v / 4.0 + 0.5) for u, v in square] if i < 5 else square
                for i, square in enumerate(true)]
        spread, stretched, overlap, issues = measured(some)
        self.assertEqual((spread, stretched), (4.0, 0.0))
        self.assertIn("texture detail varies 4 times", " ".join(issues))
        # Three of them drawn four times longer one way.
        some = [[(u, v * 4.0) for u, v in square] if i < 3 else square
                for i, square in enumerate(true)]
        spread, stretched, overlap, issues = measured(some)
        self.assertEqual(stretched, 0.3)
        self.assertIn("30% of the surface has UVs stretched", " ".join(issues))
        # Turning or mirroring the drawing stretches nothing.
        some = [[(0.5 - v, u) for u, v in square] for square in true]
        self.assertEqual(measured(some)[1], 0.0)
        # All of them drawn on the same square of the map.
        spread, stretched, overlap, issues = measured([true[0]] * 10)
        self.assertEqual((spread, stretched), (1.0, 0.0))
        self.assertAlmostEqual(overlap, 0.9, delta=0.01)
        # Two of them on one square, the rest apart.
        self.assertAlmostEqual(measured([true[1]] + true[1:])[2], 0.1, delta=0.01)
        self.assertIn("lies on top of other UVs", " ".join(issues))
        # Two halves of a cut square, drawn side by side in one box: apart.
        r = check([(0, 0, 0), (0, 0, 1), (1, 0, 1), (1, 0, 0)], [[0, 1, 2], [0, 2, 3]],
                  uv=[(0, 0), (0, 1), (1, 1), (0, 0), (1, 1), (1, 0)])
        self.assertEqual((r["uv_overlap"], r["uv_stretched"], r["uv_density_spread"]),
                         (0.0, 0.0, 1.0))

    def test_above_the_cap_only_counts_are_made(self):
        r = check(BOX_P, BOX_F, cap=5)
        self.assertEqual((r["polys"], r["quads"]), (6, 6))
        self.assertIsNone(r["open_edges"])
        self.assertIsNone(r["hard_edges"])
        self.assertIn("only counts", r["skipped"][0])
        self.assertNotIn("open edges", " ".join(r["issues"]))

    def test_crossing_faces_are_self_intersections_and_overlapping_pieces(self):
        points, faces = boxes((0, 0, 0), (.5, .3, .2))
        # Box one's +x and +y faces (prims 1 and 5) meet box two's -z face (6).
        r = check(points, faces, hits=[(1, 5, 6)])
        self.assertEqual((r["self_intersections"], r["overlapping_pieces"]), (3, 1))
        self.assertEqual(fracture(r), (False, ["self_intersections",
                                               "overlapping_pieces"]))
        self.assertTrue(r["issues"][0].startswith("3 polygons cutting through"))
        self.assertIn("boolean", r["issues"][0])

    def test_hits_on_a_triangulated_copy_are_mapped_back(self):
        points, faces = boxes((0, 0, 0), (.5, .3, .2))
        triangle_to_prim = [p for p in range(12) for _ in (0, 1)]
        r = check(points, faces, hits=[(2, 10, 12)], hit_map=triangle_to_prim)
        self.assertEqual(r["self_intersections"], 3)
        self.assertEqual(sorted(r["examples"]["self_intersections"]), [1, 5, 6])

    def test_flush_contact_is_not_an_overlap(self):
        points, faces = boxes((0, 0, 0), (1, .3, .2))
        # Box one's +x face (1) and box two's -x face (9) share a plane.
        r = check(points, faces, hits=[(1, 5, 9), (1, 9)])
        self.assertEqual((r["self_intersections"], r["overlapping_pieces"]), (0, 0))
        # Box two's +z and +y faces (8, 11) meet box one's +x face at the
        # end of their shared edge: they stay on one side of it, a touch.
        r = check(points, faces, hits=[(1, 8, 11)])
        self.assertEqual((r["self_intersections"], r["overlapping_pieces"]), (0, 0))
        self.assertEqual(fracture(r), (True, []))

    def test_a_box_inside_another_overlaps_without_crossing(self):
        points, faces = boxes((0, 0, 0), (0, 0, 0), size=0.3)
        r = check(points, faces, hits=[])
        self.assertEqual((r["self_intersections"], r["overlapping_pieces"]), (0, 1))
        points, faces = boxes((0, 0, 0), (3, 0, 0))
        self.assertEqual(check(points, faces, hits=[])["overlapping_pieces"], 0)

    def test_a_box_seated_into_another_reports_how_deep(self):
        # A half-size box centred 0.74 up: its foot sinks 0.01 into the first.
        points, faces = boxes((0, 0, 0), (0, .74, 0), size=0.5)
        r = check(points, faces, hits=[])
        self.assertEqual((r["overlapping_pieces"], r["enclosed_pieces"]), (1, 0))
        self.assertEqual(len(r["overlaps"]), 1)
        self.assertAlmostEqual(r["overlaps"][0]["depth"], 0.01, places=4)
        self.assertEqual(r["overlap_depth_max"], r["overlaps"][0]["depth"])
        prims = r["overlaps"][0]["prims"]
        self.assertTrue(prims[0] < 6 <= prims[1])
        self.assertIn("up to 0.01 m deep", r["issues"][0])

    def test_flush_boxes_have_no_overlap_and_no_depth(self):
        points, faces = boxes((0, 0, 0), (0, 1, 0))
        r = check(points, faces, hits=[])
        self.assertEqual((r["overlapping_pieces"], r["enclosed_pieces"], r["overlaps"],
                          r["overlap_depth_max"]), (0, 0, [], None))
        self.assertEqual([i for i in r["issues"] if "piece" in i], [])

    def test_a_box_wholly_inside_another_is_enclosed(self):
        points, faces = boxes((0, 0, 0), (0, 0, 0), size=0.3)
        r = check(points, faces, hits=[])
        self.assertEqual((r["overlapping_pieces"], r["enclosed_pieces"]), (1, 1))
        self.assertAlmostEqual(r["overlaps"][0]["depth"], 0.35, places=3)
        self.assertTrue(any(i.startswith("1 closed piece wholly inside another")
                            for i in r["issues"]))
        # Unmeasured: nothing is claimed.
        r = check(BOX_P, BOX_F)
        self.assertIsNone(r["enclosed_pieces"])
        self.assertIsNone(r["overlaps"])

    def test_faces_crossing_with_no_vertex_inside_still_have_a_depth(self):
        # A long thin box (x and y -0.05..0.05, z -1.5..1.5) through the
        # middle of a unit box: faces cross (hits given), but no vertex of
        # either lies inside the other. The bar's side faces lie 0.45 from
        # the box's x and y faces.
        bar = [(x * 0.1, y * 0.1, z * 3.0) for x, y, z in BOX_P]
        points = BOX_P + bar
        faces = BOX_F + [[i + 8 for i in f] for f in BOX_F]
        r = check(points, faces, hits=[(2, 7)])
        self.assertEqual(r["overlapping_pieces"], 1)
        self.assertAlmostEqual(r["overlaps"][0]["depth"], 0.45, places=3)
        self.assertAlmostEqual(r["overlap_depth_max"], 0.45, places=3)

    def test_bars_crossing_like_a_plus_with_no_vertex_inside_have_a_depth(self):
        # Bar A: x -2..2, y and z -0.1..0.1. Bar B: x -0.2..0.2, y -2..2,
        # z -0.3..0.3. They cross in the middle and no corner of either lies
        # inside the other. The deepest part of A below B's surface is on A's
        # side faces at x = 0: 0.2 from B's x faces and from its z faces.
        a = [(x * 4.0, y * 0.2, z * 0.2) for x, y, z in BOX_P]
        b = [(x * 0.4, y * 4.0, z * 0.6) for x, y, z in BOX_P]
        faces = BOX_F + [[i + 8 for i in f] for f in BOX_F]
        r = None
        for face_a in range(6):
            for face_b in range(6, 12):
                r = check(a + b, faces, hits=[(face_a, face_b)])
                if r["overlapping_pieces"]:
                    break
            if r["overlapping_pieces"]:
                break
        self.assertEqual(r["overlapping_pieces"], 1)
        self.assertAlmostEqual(r["overlaps"][0]["depth"], 0.2, places=3)
        self.assertTrue(any("up to 0.2 m deep" in i for i in r["issues"]))

    def test_depth_is_a_lower_bound_never_more_than_the_truth(self):
        # Two unit boxes, the second pushed 0.25 into the first along x with
        # the faces crossing: the true depth is 0.25.
        points, faces = boxes((0, 0, 0), (0.75, 0.2, 0.1))
        r = check(points, faces, hits=[])
        for entry in r["overlaps"]:
            self.assertLessEqual(entry["depth"], 0.25 + 1e-9)
        self.assertGreater(r["overlaps"][0]["depth"], 0.2)

    def test_closest_distance_to_triangles(self):
        import numpy as np
        T = np.array([[[0., 0, 0], [1, 0, 0], [0, 1, 0]]])
        Q = np.array([[.25, .25, 2], [-1, -1, 0], [2, 0, 0], [.7, .7, 0],
                      [0, 2, 1], [.5, -1, 0]])
        got = model_check._closest_distance(np, Q, T)
        want = [2, 2 ** .5, 1, 0.5 ** .5 * 0.0 + abs(.7 + .7 - 1) / 2 ** .5,
                2 ** .5, 1]
        for g, w in zip(got, want):
            self.assertAlmostEqual(float(g), w, places=9)
        # The nearest of several triangles.
        T2 = np.concatenate([T, T + np.array([0, 0, 5.])])
        self.assertAlmostEqual(float(model_check._closest_distance(
            np, np.array([[.2, .2, 4.]]), T2)[0]), 1.0)

    def test_coplanar_shifted_boxes_overlap(self):
        points, faces = boxes((0, 0, 0), (.5, 0, 0))
        self.assertEqual(check(points, faces, hits=[])["overlapping_pieces"], 1)

    def test_unmeasured_intersections_leave_fracture_open(self):
        r = check(BOX_P, BOX_F)
        self.assertIsNone(r["self_intersections"])
        self.assertIsNone(r["overlapping_pieces"])
        self.assertEqual(fracture(r), (None, []))
        self.assertEqual(fracture(check(BOX_P, BOX_F, hits=[])), (True, []))

    def test_a_skin_is_thin(self):
        skin = [(x, y, z * 0.001) for x, y, z in BOX_P]
        r = check(skin, BOX_F, hits=[])
        self.assertEqual(r["thin"], 1)
        self.assertEqual(fracture(r), (True, []))      # thin does not block
        self.assertEqual(check(BOX_P, BOX_F, hits=[])["thin"], 0)

    def test_two_pieces(self):
        moved = [(x + 3, y, z) for x, y, z in BOX_P]
        faces = BOX_F + [[i + 8 for i in f][::-1] for f in BOX_F]
        r = check(BOX_P + moved, faces)
        self.assertEqual((r["pieces"], r["inside_out"]), (2, 1))


def sphere(rows=24, cols=48, bumps=0.0, grain=40.0):
    """A UV sphere of radius 1 as points and faces (triangles at the poles),
    its radius multiplied by 1 + bumps * a product of sines of `grain` waves
    per unit, so it is rough at one scale."""
    import numpy as np
    points = [(0.0, 1.0, 0.0)]
    for i in range(1, rows):
        theta = math.pi * i / rows
        for j in range(cols):
            phi = 2 * math.pi * j / cols
            points.append((math.sin(theta) * math.cos(phi), math.cos(theta),
                           math.sin(theta) * math.sin(phi)))
    points.append((0.0, -1.0, 0.0))
    p = np.array(points)
    if bumps:
        wobble = (np.sin(grain * p[:, 0]) * np.sin(0.93 * grain * p[:, 1] + 1.0)
                  * np.sin(1.07 * grain * p[:, 2] + 2.0))
        p = p * (1.0 + bumps * wobble)[:, None]
    ring = lambda i, j: 1 + (i - 1) * cols + j % cols
    south = len(points) - 1
    faces = [[0, ring(1, j + 1), ring(1, j)] for j in range(cols)]
    for i in range(1, rows - 1):
        faces += [[ring(i, j), ring(i, j + 1), ring(i + 1, j + 1), ring(i + 1, j)]
                  for j in range(cols)]
    faces += [[south, ring(rows - 1, j), ring(rows - 1, j + 1)] for j in range(cols)]
    return [tuple(x) for x in p.tolist()], faces


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed (Houdini has it)")
class SurfaceDetail(unittest.TestCase):
    """surface_detail and form_detail: the mean angle between neighbouring
    faces over the angle of a smooth sphere of the same size and polygon size.
    Measured in hython on Houdini's own spheres: 0.98 to 0.99 from 1,700 to
    28,000 polygons."""

    def detail(self, points, faces):
        r = check(points, faces)
        return r["surface_detail"], r["form_detail"]

    def test_a_smooth_sphere_reads_about_one_at_any_polygon_count(self):
        for rows, cols in ((12, 24), (24, 48), (48, 96)):
            fine, form = self.detail(*sphere(rows, cols))
            self.assertAlmostEqual(fine, 1.0, delta=0.12, msg=(rows, cols))
            self.assertAlmostEqual(form, 1.0, delta=0.12, msg=(rows, cols))

    def test_a_noised_sphere_reads_higher_and_rises_with_the_amplitude(self):
        reads = [self.detail(*sphere(48, 96, bumps=amp))[0] for amp in (0.0, 0.01, 0.03, 0.08)]
        self.assertEqual(reads, sorted(reads))
        self.assertGreater(reads[-1], 2 * reads[0])

    def test_fine_grain_reads_above_the_form_and_broad_lumps_read_high_in_both(self):
        grain_fine, grain_form = self.detail(*sphere(48, 96, bumps=0.02, grain=250.0))
        lump_fine, lump_form = self.detail(*sphere(48, 96, bumps=0.08, grain=5.0))
        self.assertGreater(grain_fine, 1.5)
        self.assertLess(grain_form, 0.7 * grain_fine)
        self.assertGreater(lump_form, 1.15)
        self.assertGreater(lump_form, 0.8 * lump_fine)

    def test_a_box_reads_below_a_sphere(self):
        fine, _form = self.detail(BOX_P, BOX_F)
        self.assertLess(fine, 1.0)

    def test_nothing_to_measure_is_none_not_a_crash(self):
        empty = check([], [])
        self.assertEqual((empty["surface_detail"], empty["form_detail"]), (None, None))
        triangle = check([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [[0, 1, 2]])
        self.assertEqual((triangle["surface_detail"], triangle["form_detail"]), (None, None))
        single_point = check([(0, 0, 0)], [])
        self.assertIsNone(single_point["surface_detail"])

    def test_a_model_over_the_cap_reports_none(self):
        r = check(BOX_P, BOX_F, cap=2)
        self.assertIsNone(r["surface_detail"])


class Issues(unittest.TestCase):
    CLEAN ={"points": 24, "prims": 26, "polys": 26, "tris": 8, "quads": 18,
             "ngons": 0, "open_edges": 0, "nonmanifold_edges": 0,
             "degenerate_prims": 0, "duplicate_points": 0, "unused_points": 0,
             "inconsistent_winding": 0, "inside_out": 0, "hard_edges": 0,
             "hard_edge_share": 0.0, "uv": "vertex", "uv_flipped": 0,
             "uv_zero": 0, "uv_outside": 0.0}

    def test_a_clean_model_has_no_issues(self):
        self.assertEqual(model_check.issues(dict(self.CLEAN)), [])

    def test_worst_first_with_counts_and_the_fixing_node(self):
        r = dict(self.CLEAN, open_edges=412, nonmanifold_edges=2, ngons=1,
                 hard_edges=30, hard_edge_share=0.25, uv=None, unused_points=3)
        found = model_check.issues(r)
        self.assertEqual([s.split(" ")[0] for s in found],
                         ["2", "412", "30", "1", "no", "3"])
        self.assertEqual(found[1], "412 open edges: the mesh is not closed "
                                   "(polyfill, or fuse then clean)")
        self.assertIn("25% of edges", found[2])
        self.assertIn("polybevel", found[2])
        self.assertTrue(found[3].startswith("1 n-gon "))

    def test_cuts_and_overlaps_rank_right_after_non_manifold_edges(self):
        found = model_check.issues(dict(
            self.CLEAN, nonmanifold_edges=1, self_intersections=40,
            overlapping_pieces=2, inside_out=1, thin=1))
        self.assertEqual([s.split(" ")[0] for s in found], ["1", "40", "2", "1", "1"])
        self.assertIn("vdbfrompolygons then convertvdb", found[1])
        self.assertIn("boolean union", found[2])
        self.assertIn("thinner than 0.5%", found[4])

    def test_overlap_wording_reports_and_leaves_the_call_to_the_reader(self):
        found = model_check.issues(dict(
            self.CLEAN, overlapping_pieces=12, overlap_depth_max=0.02))
        self.assertEqual(found, [
            "12 pairs of closed pieces pass into each other, up to 0.02 m deep: "
            "right where joined parts are seated for a render, a fault where the "
            "parts are not joined; for fracture or a simulation make them meet "
            "flush or boolean union"])
        found = model_check.issues(dict(
            self.CLEAN, overlapping_pieces=1, overlap_depth_max=None,
            enclosed_pieces=2))
        self.assertTrue(found[0].startswith("1 pair of closed pieces passes into each other: "))
        self.assertNotIn("deep", found[0])
        self.assertEqual(found[1], "2 closed pieces wholly inside another: "
                                   "hidden geometry (delete it, or boolean union)")

    def test_what_blocks_a_fracture(self):
        ready = dict(self.CLEAN, self_intersections=0, overlapping_pieces=0)
        self.assertEqual(model_check.fracture(ready), (True, []))
        # Looks and texturing do not block a fracture, nor do duplicates.
        self.assertEqual(model_check.fracture(dict(
            ready, hard_edges=12, ngons=3, uv=None, duplicate_points=4,
            thin=1, unused_points=2)), (True, []))
        self.assertEqual(model_check.fracture(dict(
            ready, open_edges=4, inside_out=1, overlapping_pieces=1)),
            (False, ["open_edges", "inside_out", "overlapping_pieces"]))
        self.assertEqual(model_check.fracture(dict(ready, self_intersections=None)),
                         (None, []))
        self.assertEqual(model_check.fracture(dict(
            ready, self_intersections=None, open_edges=2)), (False, ["open_edges"]))
        self.assertEqual(model_check.fracture({"polys": 0}), (False, ["polys"]))

    def test_small_uv_spill_is_ignored(self):
        self.assertEqual(model_check.issues(dict(self.CLEAN, uv_outside=0.004)), [])
        self.assertIn("uvlayout",
                      model_check.issues(dict(self.CLEAN, uv_outside=0.2))[0])

    def test_primitives_that_are_not_polygons_are_named_by_type(self):
        found = model_check.issues(dict(
            self.CLEAN, unmeasured_prims={"Volume": 2, "MetaBall": 1}))
        self.assertEqual(found, [
            "3 primitives are not polygons (2 Volume, 1 MetaBall) and were not "
            "measured: convert to polygons first (convertvolume, convertvdb)"])
        self.assertEqual(model_check.unmeasured_sentence({"VDB": 1}),
                         "1 primitive is not a polygon (1 VDB) and was not measured: "
                         "convert to polygons first (convertvolume, convertvdb)")
        self.assertEqual(model_check.issues(dict(self.CLEAN, unmeasured_prims={})), [])
        self.assertIsNone(model_check.unmeasured_sentence(None))

    def test_converted_surfaces_are_said_as_a_fact(self):
        self.assertEqual(
            model_check.converted_sentence({"Tube": 4}),
            "4 Tube primitives were measured as the polygons they convert to "
            "(primitive numbers in examples refer to that converted copy)")
        self.assertTrue(model_check.converted_sentence({"Sphere": 1}).startswith(
            "1 Sphere primitive was measured"))

    def test_a_node_that_is_not_what_the_object_shows_is_told_from_one_that_is(self):
        walls = {"points": 700, "prims": 812, "bmin": [0, 0, 0], "bmax": [10, 6, 8]}
        shown = {"points": 900, "prims": 1240, "bmin": [0, 0, 0], "bmax": [10, 9, 8]}
        self.assertFalse(model_check.same_geometry(walls, shown))
        self.assertEqual(
            model_check.displayed_sentence("/obj/h/walls_cut", "/obj/h/OUT", walls, shown),
            "/obj/h/walls_cut is not what the object shows: /obj/h/OUT has 1,240 "
            "primitives against 812 measured here")
        # A null after the node: the same geometry, to float noise.
        same = dict(walls, bmax=[10.0000001, 6, 8])
        self.assertTrue(model_check.same_geometry(walls, same))
        # Same counts, moved: still a different geometry.
        moved = dict(walls, bmin=[1, 0, 0], bmax=[11, 6, 8])
        self.assertFalse(model_check.same_geometry(walls, moved))
        self.assertIn("same counts", model_check.displayed_sentence("a", "b", walls, moved))

    def test_nothing_to_check(self):
        self.assertIn("1 packed", model_check.issues(
            {"polys": 0, "prims": 1, "other": {"packed": 1}})[0])
        self.assertIn("no geometry", model_check.issues({"polys": 0, "prims": 0})[0])

    def test_placement(self):
        self.assertEqual(model_check.placement((-1, 0, -2), (1, 3, 2)),
                         {"size": [2.0, 3.0, 4.0], "min_y": 0.0,
                          "origin": [0.5, 0.0, 0.5]})
        self.assertEqual(model_check.placement((0, 0, 0), (1, 0, 1))["origin"],
                         [0.0, 0.5, 0.0])


class Wiring(unittest.TestCase):
    def test_it_is_a_read_only_tool_shown_in_every_mode(self):
        self.assertIn("check_model", policy.ALL_TOOLS)
        self.assertIn("check_model", policy.READ_ONLY)
        self.assertNotIn("check_model", policy.HIDDEN)
        for mode in policy.CHAT_MODES:
            self.assertIn(TOOL, policy.allowed_tools(mode), mode)
            for built in (False, True):
                self.assertNotIn(TOOL, policy.disallowed_tools(mode, built), mode)
            everyday, _rest = policy.ordered_tools(mode)
            self.assertIn(TOOL, everyday[:100], mode)

    def test_the_prompts_point_at_it(self):
        self.assertIn("check_model", policy.SYSTEM_PROMPT)

    def test_the_tool_calls_the_bridge_command(self):
        try:
            from houdini_copilot_mcp import server
            from houdini_copilot_mcp.tools import geometry
        except ImportError as error:   # the mcp package is not installed
            self.skipTest(str(error))
        self.assertIn("check_model", server.mcp.instructions)
        listed = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
        summary = listed["check_model"].description.split("\n\nArgs:")[0]
        self.assertLessEqual(len(summary.splitlines()), 3)
        self.assertEqual(listed["check_model"].inputSchema["required"], ["node_path"])

        calls = []

        class Bridge:
            async def execute(self, command, params=None):
                calls.append((command, params))
                return {"clean": True}

        saved = geometry._get_bridge
        geometry._get_bridge = lambda ctx: Bridge()
        try:
            content = asyncio.run(server.mcp.call_tool(
                "check_model", {"node_path": "/obj/geo1/OUT"}))
        finally:
            geometry._get_bridge = saved
        self.assertEqual(calls, [("geometry.check_model", {"node_path": "/obj/geo1/OUT"})])
        self.assertEqual(content[0].text, '{"clean":true}')


if __name__ == "__main__":
    unittest.main()
