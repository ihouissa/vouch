"""Independent beam, truss and portal reference solutions, SI units."""
import json
import math
import unittest
from copy import deepcopy

from vouch.analysis import AnalysisError, solve_frame, warehouse_analysis


FRAME = dict(kind="frame", start="A", end="B", section_area=.012,
             elastic_modulus=210e9, inertia=8.1e-5)
FIXED = (True, True, True)
PIN = (True, True, False)
ROLLER = (False, True, False)
WAREHOUSE = dict(width=20, height=6, pitch=10, length=30, bay=6,
                 elastic_modulus=200e9, section_area=.015, inertia=.00025,
                 support="fixed", joint="rigid", line_load=5000)


def energy_portal(case):
    """Force method on half a symmetric portal, without matrix stiffness.

    Coefficients give the axial force N and moment M at a cut in terms of
    [known loads, base horizontal reaction H, base moment C, dummy downward
    ridge force P]. Integrate N²/EA + M²/EI exactly by monomial products.
    Compatibility requires U,H = U,C = 0 for fixed bases and U,H = C = 0
    for pinned bases. Castigliano U,P gives downward crown deflection.
    """
    h = case["height"]
    angle = math.radians(case["pitch"])
    c, s = math.cos(angle), math.sin(angle)
    L = case["width"] / (2*c)
    q = case["line_load"]
    EA = case["elastic_modulus"] * case["section_area"]
    EI = case["elastic_modulus"] * case["inertia"]
    integrals = [
        # distance, rigidity, polynomials in distance from bottom/eave
        (h, EA, [[-q*L], [], [], [-1]]),
        (h, EI, [[], [0, -1], [-1], []]),
        (L, EA, [[-q*s*L, q*s], [-c], [], [-s]]),
        (L, EI, [[0, q*c*L, -q*c/2], [-h, -s], [-1], [0, c]]),
    ]

    def coeff(i, j):
        total = 0
        for length, rigidity, contributions in integrals:
            for a, x in enumerate(contributions[i]):
                for b, y in enumerate(contributions[j]):
                    power = a+b+1
                    total += x*y*length**power/power/rigidity
        return total

    hh, hc, cc = coeff(1, 1), coeff(1, 2), coeff(2, 2)
    ah, ac = -coeff(1, 0), -coeff(2, 0)
    if case["support"] == "fixed":
        det = hh*cc - hc*hc
        H, C = (ah*cc-ac*hc)/det, (ac*hh-ah*hc)/det
    else:
        H, C = ah/hh, 0
    lowering = coeff(3, 0) + H*coeff(3, 1) + C*coeff(3, 2)
    return (H, q*L, C, -lowering)


class StaticTests(unittest.TestCase):
    def check(self, value, target):
        self.assertTrue(math.isclose(value, target, rel_tol=1e-8, abs_tol=1e-9),
                        (value, target))

    def test_portal_independent_energy_integrals(self):
        for support in ("pinned", "fixed"):
            for pitch in (0, 6, 13.25, 27.5, 45, 61):
                for width, height, load in ((20., 6., 5000.), (8.32, 4.2, 735.)):
                    with self.subTest(support=support, pitch=pitch, width=width):
                        case = dict(WAREHOUSE, support=support, pitch=pitch,
                                    width=width, height=height, line_load=load)
                        H, V, C, uy = energy_portal(case)
                        out = warehouse_analysis(case)
                        self.assertEqual(out["status"], "calculated", out["issues"])
                        results = out["results"]
                        for base, truth in (("left_base", (H, V, C)), ("right_base", (-H, V, -C))):
                            for calc, target in zip(results["reactions"][base], truth):
                                self.check(calc, target)
                        self.check(out["summary"]["ridge_vertical_m"], uy)
                        self.check(out["summary"]["applied_vertical_N"], -2*V)
                        self.assertLess(max(map(abs, results["equilibrium"].values())), 1e-5)
                        self.assertTrue(out["review_required"])
                        self.assertEqual(out["wind"]["status"], "blocked")
                        json.dumps(out, allow_nan=False)

    def test_revision_scope(self):
        original = deepcopy(WAREHOUSE)
        base = warehouse_analysis(original)
        extended = warehouse_analysis(dict(original, length=36))
        raised = warehouse_analysis(dict(original, length=36, pitch=15))
        self.assertEqual(base["geometry"]["frame_count"], 6)
        self.assertEqual(extended["geometry"]["frame_count"], 7)
        # A fixed line load on an individual frame is independent of bay count.
        self.assertEqual(base["results"], extended["results"])
        self.assertNotEqual(raised["results"], extended["results"])
        self.assertEqual(original, WAREHOUSE)

    def test_missing_fields_never_inferred(self):
        for key in WAREHOUSE:
            params = dict(WAREHOUSE)
            del params[key]
            result = warehouse_analysis(params)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["results"], {})
            self.assertEqual(result["missing"], [key])
            if key in ("section_area", "joint", "line_load", "support"):
                self.assertEqual(result["geometry"]["frame_count"], 6)

    def test_malformed_values(self):
        for key, value in [
            ("pitch", 90), ("pitch", -1), ("pitch", float("inf")),
            ("length", True), ("bay", 0), ("bay", .00001), ("length", 31),
            ("line_load", float("nan")), ("line_load", -1), ("joint", "hinged"),
            ("height", []), ("support", ["pinned"]), ("section_area", "250"),
            ("elastic_modulus", -100), ("inertia", 0), ("width", 10**350),
            ("inertia", 1e-300), ("roof_form", "mono"), ("overhang", .6), ("ridge", "width"),
        ]:
            with self.subTest(key=key, value=value):
                result = warehouse_analysis(dict(WAREHOUSE, **{key: value}))
                self.assertEqual(result["status"], "blocked")
                self.assertTrue(result["issues"])
                json.dumps(result, allow_nan=False)
        self.assertEqual(warehouse_analysis(None)["status"], "blocked")
        result = warehouse_analysis(dict(WAREHOUSE, line_load=0))
        self.assertEqual(result["summary"]["ridge_vertical_m"], 0)

    def test_cantilever_inclined_global_rotation_and_integral_fields(self):
        E, A, I = (FRAME[k] for k in ("elastic_modulus", "section_area", "inertia"))
        N, P, L, moment, fibre = 1.2e4, 400., 5., 200., .2
        for angle in (0., math.pi/2, -1.23, 2.56):
            c, s = math.cos(angle), math.sin(angle)
            nodes = {"A": (0, 0), "B": (L*c, L*s)}
            result = solve_frame(nodes, {"m": dict(FRAME, fibre=fibre)}, {"A": FIXED},
                                 {"B": [N*c-P*s, N*s+P*c, moment]})
            self.check(result["reactions"]["A"][2], -(P*L+moment))
            self.check(result["displacements"]["B"][2], (P*L**2/2 + moment*L)/(E*I))
            for point in result["members"]["m"]["stations"]:
                x = point["x_m"]
                u, v = N*x/(E*A), (P*x*x*(3*L-x)/6 + moment*x*x/2)/(E*I)
                self.check(point["ux_m"], c*u - s*v)
                self.check(point["uy_m"], s*u + c*v)
                self.check(point["axial_N"], N)
                self.check(point["axial_strain"], N/(E*A))
                self.check(point["stress_plus_Pa"], N/A-(P*(L-x)+moment)*fibre/I)

    def test_beam_uniform_load_reversed_and_hinges(self):
        w, L = 2350., 7.5
        EI = FRAME["elastic_modulus"] * FRAME["inertia"]
        nodes = {"A": (0., 0.), "B": (L, 0.)}
        for reverse in (False, True):
            for hinge in (False, True):
                frame = dict(FRAME, uniform=(0., -w), released=[hinge, hinge])
                if reverse:
                    frame.update(start="B", end="A")
                r = solve_frame(nodes, {"m": frame}, {"A": PIN, "B": ROLLER}, {})
                for node in nodes:
                    self.check(r["reactions"][node][1], w*L/2)
                for point in r["members"]["m"]["stations"]:
                    x = point["x_m"]
                    self.check(point["uy_m"], -w*x*(L**3-2*L*x*x+x**3)/(24*EI))
                    self.check(point["moment_Nm"], (-1 if reverse else 1)*w*x*(L-x)/2)

    def test_fixed_fixed_uniform_bubble_displacement(self):
        w, L = 3100., 4.
        EI = FRAME["elastic_modulus"] * FRAME["inertia"]
        frame = dict(FRAME, uniform=[0, -w])
        out = solve_frame({"A": [0, 0], "B": [L, 0]}, {"m": frame},
                          {"A": FIXED, "B": FIXED}, {})
        mid = out["members"]["m"]["stations"][4]
        self.check(mid["uy_m"], -w*L**4/(384*EI))
        self.check(mid["moment_Nm"], w*L**2/24)
        self.check(out["reactions"]["A"][2], w*L**2/12)
        self.assertIsNone(out["scaled_condition_number"])

    def test_pin_ended_propped_cantilever(self):
        L, w = 6., 710.
        frame = dict(FRAME, uniform=[0, -w], released=[False, True])
        out = solve_frame({"A": [0, 0], "B": [L, 0]}, {"m": frame},
                          {"A": FIXED, "B": ROLLER}, {})
        self.check(out["reactions"]["A"][2], w*L**2/8)
        self.check(out["reactions"]["B"][1], 3*w*L/8)
        self.check(out["members"]["m"]["local_end_actions_N_N_Nm"][5], 0.)

    def test_two_bar_truss(self):
        nodes = {"L": [-3, 0], "R": [3, 0], "T": [0, 4]}
        E, A, P = 205.e9, .005, 12700.
        bars = {key: dict(kind="truss", start=key, end="T",
                          elastic_modulus=E, section_area=A) for key in ("L", "R")}
        out = solve_frame(nodes, bars, {"L": PIN, "R": PIN}, {"T": [0, -P, 0]})
        self.assertIsNone(out["displacements"]["T"][2])
        self.check(out["displacements"]["T"][1], -P*5/(2*.8**2*E*A))
        for key in bars:
            self.check(out["members"][key]["stations"][0]["axial_N"], -P/(2*.8))

    def test_reject_incomplete_or_unstable_models(self):
        nodes = {"A": [0., 0], "B": [4., 0]}
        for member, supports, loads in [
            (dict(FRAME, end="A"), {"A": FIXED}, {}),
            (dict(FRAME, end="Q"), {"A": FIXED}, {}),
            (dict(FRAME, uniform=[1]), {"A": FIXED}, {}),
            (dict(FRAME, weight=10), {"A": FIXED}, {}),
            (dict(FRAME, released=[False, True]), {"A": FIXED}, {"B": [0, 0, 1]}),
            (FRAME, {"Q": FIXED}, {}), (FRAME, {"A": [1, 1, 1]}, {}),
            (FRAME, {"A": PIN}, {}), (FRAME, {}, {}),
            (FRAME, {"A": FIXED}, {"X": [1, 0, 0]}),
        ]:
            with self.assertRaises(AnalysisError):
                solve_frame(nodes, {"m": member}, supports, loads)
        with self.assertRaises(AnalysisError):
            solve_frame(dict(nodes, dangling=[3, 1]), {"m": FRAME}, {"A": FIXED}, {})
        with self.assertRaises(AnalysisError):
            solve_frame(nodes, {"m": FRAME}, {"A": FIXED}, {}, stations=1)
        with self.assertRaises(AnalysisError):
            solve_frame({str(i): [i, i] for i in range(257)}, {"m": FRAME}, {"A": FIXED}, {})


if __name__ == "__main__":
    unittest.main()
