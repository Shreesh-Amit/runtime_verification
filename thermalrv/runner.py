"""Running one scenario under one setup.

The simulator and the framework run in lockstep in one process:

    every 1 ms           the simulator advances one step
    every ~100 ms        the framework takes a sample: the simulator first
                         brings its files up to date, the framework reads them,
                         decides and writes, and the simulator applies the new
                         cpu.max limits

The ~100 ms is the nominal sample period plus a random delay of up to
MAX_JITTER, standing in for OS-induced jitter (preemption, interrupts...).
"""

import random
import shutil
from dataclasses import dataclass

from .files import Layout, format_cpu_max, write_atomic
from .framework import Framework
from .scenarios import FIXED_CAP, HEAT_FACTORS, WARMUP
from .simulator import BestEffortApp, ChipConfig, CriticalApp, Simulator
from .spec import load_user_spec

SETUPS = ("platform_only", "fixed_cap", "framework")
MAX_JITTER = 0.03  # s


@dataclass
class RunResult:
    scenario: object
    setup: str
    simulator: Simulator
    framework: Framework
    admitted: list


def run(scenario, setup, platform, sim_root, seed=1):
    if setup not in SETUPS:
        raise ValueError(f"unknown setup {setup!r}; choose from {SETUPS}")
    spec = load_user_spec(scenario.spec_file, platform)

    # A fresh folder that plays the role of "/" for this run.
    root = sim_root / f"{scenario.name}-{setup}"
    if root.exists():
        shutil.rmtree(root)
    layout = Layout(root)

    sim = Simulator(
        ChipConfig.from_platform(platform), layout,
        ambient=scenario.ambient,
        critical=[CriticalApp(app) for app in spec.critical],
        best_effort=[BestEffortApp(app, HEAT_FACTORS[app.name], scenario.demand[app.name])
                     for app in spec.best_effort],
        background=scenario.background,
    )
    framework = Framework(spec, platform, layout, act=(setup == "framework"))

    if setup == "fixed_cap":
        # The administrator caps every best-effort workload once, at the start.
        for app in spec.best_effort:
            write_atomic(layout.workload_cgroup(app.name) / "cpu.max", format_cpu_max(FIXED_CAP))
        sim.apply_cgroup_limits()

    rng = random.Random(seed)
    period = platform.controller.sample_period
    next_sample = period
    admitted = None

    while sim.time < scenario.duration:
        sim.step()

        if admitted is None and sim.time >= WARMUP:
            # Only the framework does admission control; the baselines start everything.
            if framework.act:
                admitted = framework.admit(sim.time)
            else:
                admitted = [app.name for app in spec.critical]
            sim.start(admitted + [app.name for app in spec.best_effort])

        if sim.time >= next_sample:
            sim.sync_files()
            framework.tick(sim.time)
            sim.apply_cgroup_limits()
            next_sample += period + rng.uniform(0, MAX_JITTER)

    return RunResult(scenario, setup, sim, framework, admitted)


def summarise(result):
    """The numbers compared between setups."""
    sim, fw = result.simulator, result.framework
    summary = {
        "peak_T_max": max(row["T_max"] for row in sim.history),
        "throttled_s": sim.throttled_seconds,
        "be_work": sum(app.work_done for app in sim.best_effort),
        "misses": {},
        "verdicts": fw.monitor.verdicts(),
        "rejected": [app.name for app in sim.critical if app.name not in result.admitted],
    }
    for app in sim.critical:
        if app.name in result.admitted:
            summary["misses"][app.name] = (app.misses, app.releases)
    return summary
