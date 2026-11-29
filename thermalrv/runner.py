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

    if framework.trace:
        framework.finish(framework.trace[-1]["t"])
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
    summary["overhead"] = overhead(fw)
    return summary


def percentile(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1)))]


def overhead(framework):
    """What the framework itself cost, from its per-sample measurements.

    cpu_share is the framework's CPU time divided by the time it ran for, in
    percent of one CPU: what it would use on a real board sampling at the
    same rate. Only the framework's own work is counted; the simulator's
    (playing the kernel) is not.
    """
    rows = framework.overhead
    cpu = [row["cpu_us"] for row in rows]
    wall = [row["wall_us"] for row in rows]
    span_s = rows[-1]["t"] - rows[0]["t"]
    phases = {phase: sum(row[f"{phase}_us"] for row in rows) / len(rows)
              for phase in ("read", "check", "decide", "act")}
    return {
        "samples": len(rows),
        "cpu_share": 100 * sum(cpu) / (span_s * 1e6),
        "cpu_mean_us": sum(cpu) / len(cpu),
        "cpu_p99_us": percentile(cpu, 99),
        "cpu_max_us": max(cpu),
        "wall_p99_us": percentile(wall, 99),
        "wall_max_us": max(wall),
        "phase_mean_us": phases,
        "peak_stored_samples": max(row["stored_samples"] for row in rows),
    }
