"""The framework: one monitoring and control step at a time.

Every sample (nominally every 100 ms, later when the OS delays it) does:

    1. read     SignalReader turns the system's files into signals
    2. check    the Monitor updates every property's robustness and verdict
    3. decide   the Controller picks new best-effort quotas from the smallest guard margin
    4. act      the Actuator writes the quotas that changed

With act=False the framework only observes (steps 1 and 2). That is how the
baseline setups are measured: the same properties are checked, but nothing is
done about them.

Overhead: every sample records the CPU time each step took (thread CPU time, so
time the OS spends running other processes is not counted) and the wall-clock
time of the whole sample. Recording the trace row is left out: it exists for
the evaluation. Logging violations counts as part of the check step.

Every violation episode is logged: when it starts, when the property holds
again (with how long it lasted and its worst robustness), and, at the end of
the run, any episode still open. The robustness at every sample is in the trace.
"""

import time

from . import admission
from .actuator import Actuator
from .controller import SATURATED, Controller
from .monitor import EARLY_WARNINGS, Monitor
from .signals import SignalReader


class EventLog:
    """Things worth telling the user: admissions, state changes, violations."""

    def __init__(self):
        self.events = []

    def add(self, t, kind, text):
        self.events.append((t, kind, text))

    def lines(self):
        return [f"{t:8.2f} s  [{kind}] {text}" for t, kind, text in self.events]


class Framework:
    def __init__(self, spec, platform, layout, act=True):
        self.spec, self.platform, self.act = spec, platform, act
        self.log = EventLog()
        critical = [app.name for app in spec.critical]
        best_effort = [app.name for app in spec.best_effort]

        self.reader = SignalReader(layout, platform.n_cores, critical, best_effort)
        self.monitor = Monitor(spec, platform.n_cores)
        self.controller = Controller(platform.controller, platform.actuator.q_min, platform.actuator.q_max)
        self.actuator = Actuator(layout, best_effort, critical, platform.actuator, self.log)

        self.trace = []     # one row per sample, for plots and analysis
        self.overhead = []  # one row per sample: cost of each step (see the module docstring)
        self.background_samples = []

    def admit(self, t):
        """Run admission control and stop monitoring rejected applications."""
        measured = self.background_samples or [0.0]
        background = sum(measured) / len(measured)
        admitted = admission.admit(self.spec, self.platform, background, self.log, t)
        for app in self.spec.critical:
            if app.name not in admitted:
                self.monitor.remove(f"contract_{app.name}")
        return admitted

    def tick(self, t):
        """One sample at time t (the real time the sample was taken)."""
        cpu = time.thread_time_ns
        wall_start, start = time.perf_counter_ns(), cpu()

        # 1. Read.
        signals, usage, quotas = self.reader.read(t)
        self.background_samples.append(signals["u_bg"])
        after_read = cpu()

        # 2. Check.
        for episode in self.monitor.check(t, signals):
            self._log_episode(t, episode, signals)
        guard, margin = self.monitor.smallest_margin()
        after_check = cpu()

        # 3 and 4. Decide and act.
        state = None
        after_decide = after_act = after_check
        if self.act:
            old_state = self.controller.state
            new_quotas = self.controller.decide(t, margin, usage, quotas)
            after_decide = cpu()
            for name, cpus in new_quotas.items():
                if abs(cpus - quotas[name]) > 1e-9:
                    self.actuator.set_quota(t, name, cpus)
            after_act = cpu()
            state = self.controller.state
            if state != old_state:
                self._log_state_change(t, old_state, state, guard, signals)
        wall_us = (time.perf_counter_ns() - wall_start) / 1000

        self.overhead.append({
            "t": t,
            "read_us": (after_read - start) / 1000,
            "check_us": (after_check - after_read) / 1000,
            "decide_us": (after_decide - after_check) / 1000,
            "act_us": (after_act - after_decide) / 1000,
            "cpu_us": (after_act - start) / 1000,
            "wall_us": wall_us,
            "stored_samples": self.monitor.stored_samples(),
        })

        row = {"t": t, "state": state, "margin": margin, "tightest_guard": guard.name}
        row.update(signals)
        for name, prop in self.monitor.properties.items():
            row[f"rob_{name}"] = prop.robustness
        self.trace.append(row)

    def finish(self, t):
        """End of the run: log the violation episodes that are still open."""
        for episode in self.monitor.open_episodes(t):
            self._log_episode(t, episode, None)

    def _log_episode(self, t, episode, signals):
        prop = episode.prop
        lasted = f"after {episode.duration:.1f} s (worst robustness {episode.worst:.2f})"
        if prop.name in EARLY_WARNINGS:
            kind = "early warning"
            if episode.kind == "started":
                text = f"{prop.formula} predicted to fail (T_ahead {signals['T_ahead']:.1f} °C)"
            elif episode.kind == "ended":
                text = f"{prop.formula} no longer predicted to fail {lasted}"
            else:
                text = f"{prop.formula} still predicted to fail at end of run, {lasted}"
        elif episode.kind == "started":
            kind = "violation"
            n = f" (episode {prop.episodes})" if prop.episodes > 1 else ""
            text = f"{prop.name} violated{n}: {prop.formula} (robustness {prop.robustness:.2f})"
        elif episode.kind == "ended":
            kind = "recovered"
            text = f"{prop.name} holds again {lasted}"
        else:
            kind = "violation"
            text = f"{prop.name} still violated at end of run, {lasted}"
        self.log.add(t, kind, text)

    def _log_state_change(self, t, old, new, guard, signals):
        text = f"{old} -> {new} (tightest guard: {guard.name}, T_max {signals['T_max']:.1f} °C)"
        if new == SATURATED:
            # Record why the framework ran out of actions.
            text += (f"; all best-effort workloads at minimum. Load now: critical "
                     f"{signals['u_crit']:.2f} CPUs, best-effort {signals['u_be']:.2f} CPUs, "
                     f"unregistered {signals['u_bg']:.2f} CPUs")
        self.log.add(t, "state", text)
