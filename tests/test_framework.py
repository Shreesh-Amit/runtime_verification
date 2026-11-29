"""Unit tests for the framework's building blocks. Run with:

    python -m unittest discover tests
"""

import tempfile
import unittest
from pathlib import Path

from thermalrv import files, stl
from thermalrv.actuator import Actuator
from thermalrv.admission import steady_state
from thermalrv.controller import NORMAL, SATURATED, THROTTLING, Controller
from thermalrv.framework import EventLog
from thermalrv.monitor import Property
from thermalrv.spec import ActuatorConfig, load_platform, load_user_spec

ROOT = Path(__file__).resolve().parent.parent
PLATFORM = load_platform(ROOT / "config" / "platform.toml")


class StlTests(unittest.TestCase):
    def test_comparison_robustness(self):
        f = stl.parse("T_max <= 75", {"T_max"})
        self.assertEqual(f.update(0, {"T_max": 70}), 5)
        self.assertEqual(f.update(1, {"T_max": 78}), -3)

    def test_historically_uses_real_timestamps(self):
        # Samples at uneven times. The window is 1 s of *time*, not 10 samples.
        f = stl.parse("historically[0:1](T > 70)", {"T"})
        self.assertEqual(f.update(0.0, {"T": 60}), -10)  # 60 is in the window
        self.assertEqual(f.update(0.5, {"T": 75}), -10)  # 60 held until 0.5, still in [-0.5, 0.5]
        self.assertEqual(f.update(1.7, {"T": 80}), 5)    # window [0.7, 1.7]: only 75 and 80

    def test_once_with_delayed_window(self):
        f = stl.parse("once[1:2](T > 70)", {"T"})
        self.assertEqual(f.update(0.0, {"T": 75}), -stl.INF)  # nothing is 1 s old yet
        self.assertEqual(f.update(1.0, {"T": 60}), 5)          # the 75 at t = 0 is now 1 s old

    def test_implication(self):
        f = stl.parse("T > 72 -> u <= 1.5", {"T", "u"})
        self.assertEqual(f.update(0, {"T": 60, "u": 2.0}), 12)   # premise false: holds
        self.assertEqual(f.update(1, {"T": 74, "u": 2.0}), -0.5)  # premise true, u too high

    def test_rejects_bad_formulas(self):
        for text in ["T_max <= ", "always(T_max < 75)", "os.system('x') > 1",
                     "T_max < 75 junk", "historically[5:1](T_max > 1)", "rt_unknown < 3"]:
            with self.subTest(text=text), self.assertRaises(stl.SpecError):
                stl.parse(text, {"T_max"})

    def test_stored_samples_bounded_by_window(self):
        # A 1 s window sampled every 0.1 s keeps about 11 pairs, however long it runs.
        f = stl.parse("historically[0:1](T > 70) and T < 90", {"T"})
        for k in range(100):
            f.update(k * 0.1, {"T": 75})
        self.assertLessEqual(stl.stored_samples(f), 12)
        self.assertGreaterEqual(stl.stored_samples(f), 10)

    def test_rejects_deep_nesting(self):
        with self.assertRaises(stl.SpecError):
            stl.parse("not " * 20 + "T_max < 75", {"T_max"})


class EpisodeTests(unittest.TestCase):
    def test_every_violation_episode_is_reported(self):
        prop = Property("hot", "T <= 75", {"T"})
        temps = [(0.0, 74), (0.1, 75.2), (0.2, 75.4), (0.3, 74.5), (2.0, 75.3), (2.1, 76.0)]
        changes = [(t, prop.check(t, {"T": temp})) for t, temp in temps]
        reported = [(t, c.kind) for t, c in changes if c is not None]
        self.assertEqual(reported, [(0.1, "started"), (0.3, "ended"), (2.0, "started")])

        ended = changes[3][1]
        self.assertAlmostEqual(ended.start, 0.1)
        self.assertAlmostEqual(ended.duration, 0.2)
        self.assertAlmostEqual(ended.worst, -0.4)
        self.assertEqual(prop.episodes, 2)
        self.assertEqual(prop.violating_samples, 4)

        # The second episode is still open: it is reported at the end of the run.
        self.assertAlmostEqual(prop.episode_start, 2.0)
        self.assertAlmostEqual(prop.episode_worst, -1.0)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.c = Controller(PLATFORM.controller, q_min=0.1, q_max=1.0)

    def test_tighten_is_proportional_to_usage(self):
        new = self.c.decide(0, margin=0.0, usage={"a": 1.0, "b": 0.4}, quotas={"a": 1.0, "b": 1.0})
        cut = 1 - PLATFORM.controller.cut_fraction
        self.assertAlmostEqual(new["a"], 1.0 * cut)
        self.assertAlmostEqual(new["b"], 0.4 * cut)
        self.assertEqual(self.c.state, THROTTLING)

    def test_waits_between_changes(self):
        q = self.c.decide(0, 0.0, {"a": 1.0}, {"a": 1.0})
        self.assertEqual(self.c.decide(0.5, 0.0, {"a": 1.0}, q), q)  # within tighten_hold

    def test_relaxes_only_after_calm_period(self):
        q = {"a": 0.5}
        self.assertEqual(self.c.decide(0, 1.0, {"a": 0.5}, q), q)  # calm starts now
        relaxed = self.c.decide(PLATFORM.controller.relax_hold, 1.0, {"a": 0.5}, q)
        self.assertGreater(relaxed["a"], 0.5)

    def test_saturated_when_nothing_left_to_cut(self):
        self.c.decide(0, -0.1, {"a": 0.1}, {"a": 0.1})
        self.assertEqual(self.c.state, SATURATED)

    def test_normal_at_full_quota(self):
        self.c.decide(0, 0.5, {"a": 1.0}, {"a": 1.0})
        self.assertEqual(self.c.state, NORMAL)


class ActuatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.layout = files.Layout(self.tmp.name)
        self.log = EventLog()
        config = ActuatorConfig(q_min=0.1, q_max=1.0, min_interval=0.5)
        self.actuator = Actuator(self.layout, ["compress"], ["camera"], config, self.log)

    def tearDown(self):
        self.tmp.cleanup()

    def quota(self, name):
        return files.parse_cpu_max(files.read_text(self.layout.workload_cgroup(name) / "cpu.max"))

    def test_refuses_critical_and_unregistered(self):
        self.assertFalse(self.actuator.set_quota(0, "camera", 0.5))
        self.assertFalse(self.actuator.set_quota(0, "sshd", 0.5))
        self.assertFalse(self.layout.workload_cgroup("camera").exists())
        self.assertEqual(len(self.log.events), 2)

    def test_clamps_to_bounds(self):
        self.assertTrue(self.actuator.set_quota(0, "compress", 0.0))
        self.assertAlmostEqual(self.quota("compress"), 0.1)
        self.assertTrue(self.actuator.set_quota(1, "compress", 5.0))
        self.assertAlmostEqual(self.quota("compress"), 1.0)

    def test_rate_limited(self):
        self.assertTrue(self.actuator.set_quota(0, "compress", 0.5))
        self.assertFalse(self.actuator.set_quota(0.2, "compress", 0.4))
        self.assertAlmostEqual(self.quota("compress"), 0.5)


class SpecTests(unittest.TestCase):
    def write_spec(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False)
        f.write(text)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    BASE = """
user_limit = 75.0
[[critical]]
name = "camera"
core = 0
wcet_ms = 6.0
period_ms = 10.0
deadline_ms = 10.0
[[best_effort]]
name = "compress"
core = 1
"""

    def test_default_spec_is_valid(self):
        spec = load_user_spec(ROOT / "specs" / "default.toml", PLATFORM)
        self.assertEqual([a.name for a in spec.critical], ["camera", "control"])

    def test_limit_must_be_below_platform(self):
        path = self.write_spec(self.BASE.replace("75.0", "85.0"))
        with self.assertRaises(stl.SpecError):
            load_user_spec(path, PLATFORM)

    def test_cores_cannot_be_shared(self):
        path = self.write_spec(self.BASE.replace("core = 1", "core = 0"))
        with self.assertRaises(stl.SpecError):
            load_user_spec(path, PLATFORM)

    def test_bad_property_is_refused(self):
        path = self.write_spec(self.BASE + '[[property]]\nname = "p"\nformula = "rt_camera <"\n')
        with self.assertRaises(stl.SpecError):
            load_user_spec(path, PLATFORM)

    def test_reserved_property_name(self):
        path = self.write_spec(self.BASE + '[[property]]\nname = "below_user_limit"\nformula = "T_max < 1"\n')
        with self.assertRaises(stl.SpecError):
            load_user_spec(path, PLATFORM)


class AdmissionTests(unittest.TestCase):
    def test_steady_state_matches_simple_case(self):
        # With no coupling, each core settles at T_amb + (a / b) * P.
        model = PLATFORM.thermal
        no_coupling = type(model)(**{**model.__dict__, "coupling": 0.0})
        temps = steady_state(no_coupling, 2, [0.0, 1.0])
        self.assertAlmostEqual(temps[0], model.ambient_estimate)
        self.assertAlmostEqual(temps[1], model.ambient_estimate + model.heat_gain / model.cooling)


if __name__ == "__main__":
    unittest.main()
