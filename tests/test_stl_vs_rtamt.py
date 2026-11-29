"""Check our STL monitor against RTAMT, used as a reference.

RTAMT's offline dense-time evaluator computes robustness over a whole recorded
trace. Our monitor computes it online, one sample at a time. At every sample
time the two must agree.

This test needs RTAMT, which only installs on Python <= 3.12. With the venv
from the README active, on Python 3.12:
    python -m unittest tests.test_stl_vs_rtamt
It is skipped when RTAMT is not installed.
"""

import random
import unittest

from thermalrv import stl

try:
    import rtamt
except ImportError:  # pragma: no cover
    rtamt = None

FORMULAS = [
    "T > 70",
    "historically[0:2](T > 70)",
    "once[0:1.5](T > 70)",
    "once[0.5:1.5](T > 70)",
    "historically[0:1](T > 70) -> (u < 1)",
    "not historically[0:3](u > 0.5)",
    "(T > 70) and once[0:2](u <= 1)",
]


def random_trace(seed, n=200):
    """Samples with irregular gaps, like a monitor delayed by the OS."""
    rng = random.Random(seed)
    t, trace = 0.0, []
    for _ in range(n):
        trace.append((round(t, 4), rng.uniform(60, 80), rng.uniform(0, 2)))
        t += rng.uniform(0.05, 0.3)
    return trace


def rtamt_robustness(formula, trace):
    spec = rtamt.StlDenseTimeSpecification()
    spec.declare_var("T", "float")
    spec.declare_var("u", "float")
    spec.spec = formula
    spec.parse()
    result = spec.evaluate(
        ["T", [[t, T] for t, T, _ in trace]],
        ["u", [[t, u] for t, _, u in trace]],
    )

    # RTAMT returns segments [start_time, value]; a value holds until the next
    # segment starts. Look up the value at a given time.
    def at(time):
        value = None
        for start, v in result:
            if start <= time + 1e-9:
                value = v
            else:
                break
        return value

    return at


@unittest.skipIf(rtamt is None, "RTAMT is not installed")
class AgreesWithRtamt(unittest.TestCase):
    def test_formulas_on_random_traces(self):
        for formula in FORMULAS:
            for seed in range(3):
                trace = random_trace(seed)
                ours = stl.parse(formula, {"T", "u"})
                reference = rtamt_robustness(formula, trace)
                for t, T, u in trace[:-1]:  # RTAMT's last segment can be cut short
                    with self.subTest(formula=formula, seed=seed, t=t):
                        self.assertAlmostEqual(ours.update(t, {"T": T, "u": u}), reference(t), places=6)


if __name__ == "__main__":
    unittest.main()
