"""Run the experiments and write the results.

    python run.py                                  every scenario, every setup
    python run.py --scenario heavy_phased          one scenario
    python run.py --scenario light --setup framework
    python run.py --out results/tuned_margins     choose the output folder

Every run writes to a new folder, results/<date>_<time>/ (e.g.
results/2026-11-29_15-30-12/), so earlier runs are kept. results/latest points
to the newest one. --out writes to the given folder instead and leaves
results/latest alone.

Output, in the run's folder:
    run.json                         how the run was made: command, seed, scenarios, setups, git commit
    config/                          copies of platform.toml and the user specs the run used
    summary.md                       one table comparing all runs
    <scenario>.png                   the three setups side by side
    <scenario>-<setup>-events.txt    what the framework logged (admissions, state changes, violations)
    <scenario>-<setup>-trace.csv     every monitor sample: signals, robustness, controller state
    <scenario>-<setup>-overhead.csv  every monitor sample: CPU time of each framework step
"""

import argparse
import csv
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from thermalrv import plots, runner, scenarios
from thermalrv.spec import load_platform, load_user_spec

HERE = Path(__file__).parent
RESULTS = HERE / "results"


def write_trace(path, trace):
    columns = list(trace[0].keys())
    for row in trace:  # rows can gain columns later (none do today, but be safe)
        columns += [key for key in row if key not in columns]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(trace)


def summary_table(rows):
    lines = [
        "| Scenario | Setup | Deadline misses | Best-effort work (CPU·s) | Platform throttling (s) | Peak temp (°C) | Violated properties |",
        "|---|---|---|---|---|---|---|",
    ]
    for scenario, setup, s in rows:
        misses = ", ".join(f"{app} {m}/{n} ({100 * m / n:.1f} %)" for app, (m, n) in s["misses"].items())
        if s["rejected"]:
            misses += f"; rejected: {', '.join(s['rejected'])}"
        violated = ", ".join(name for name, verdict in s["verdicts"].items() if verdict == "violated") or "none"
        lines.append(f"| {scenario} | {setup} | {misses} | {s['be_work']:.1f} | "
                     f"{s['throttled_s']:.1f} | {s['peak_T_max']:.1f} | {violated} |")
    return "\n".join(lines)


OVERHEAD_NOTE = """\
Cost of the framework itself, per monitor sample (nominally every 100 ms). Only the
framework setup is shown: it runs the whole loop. The baselines run steps 1 and 2 only.

- **CPU per sample**: thread CPU time of read + check + decide + act. Time the OS
  spends on other processes is not counted. **Wall** is elapsed time for the same steps.
- **CPU share**: total CPU time / time monitored, in % of one CPU.
- **Stored samples**: past (time, value) pairs held by the STL windows: the monitor's memory.
- Measured on the machine that ran the simulation, in Python, with the files on an
  ordinary filesystem. The simulator's own work (playing the kernel) and the recording
  of traces are excluded; logging violations counts as part of the check. A slower board (e.g. a Raspberry Pi) will cost more,
  and some real thermal sensors are slow to read, so treat these as indicative."""


def overhead_table(rows):
    lines = [
        "| Scenario | Samples | CPU share (% of 1 CPU) | CPU per sample: mean / p99 / max (µs) "
        "| Wall p99 / max (µs) | Mean µs: read / check / decide / act | Peak stored samples |",
        "|---|---|---|---|---|---|---|",
    ]
    for scenario, setup, s in rows:
        if setup != "framework":
            continue
        o = s["overhead"]
        p = o["phase_mean_us"]
        lines.append(
            f"| {scenario} | {o['samples']} | {o['cpu_share']:.3f} | "
            f"{o['cpu_mean_us']:.0f} / {o['cpu_p99_us']:.0f} / {o['cpu_max_us']:.0f} | "
            f"{o['wall_p99_us']:.0f} / {o['wall_max_us']:.0f} | "
            f"{p['read']:.0f} / {p['check']:.0f} / {p['decide']:.0f} / {p['act']:.0f} | "
            f"{o['peak_stored_samples']} |")
    return "\n".join(lines)


def new_run_folder(started):
    """results/<date>_<time>/, with -2, -3... added if two runs start in the same second."""
    name = started.strftime("%Y-%m-%d_%H-%M-%S")
    folder, n = RESULTS / name, 1
    while folder.exists():
        n += 1
        folder = RESULTS / f"{name}-{n}"
    return folder


def point_latest_to(folder):
    """Make results/latest a link to the newest run's folder."""
    link = RESULTS / "latest"
    try:
        if link.is_symlink():
            link.unlink()
        elif link.exists():
            print(f"note: {link} is not a link, so it was left as it is")
            return
        link.symlink_to(folder.name, target_is_directory=True)
    except OSError as error:  # e.g. a filesystem without links
        print(f"note: could not update {link}: {error}")


def git(*command):
    try:
        out = subprocess.run(["git", *command], cwd=HERE, capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def record_run(out, started, args, chosen, setups):
    """Write run.json and copy the configuration the run used."""
    status = git("status", "--porcelain")
    info = {
        "started": started.isoformat(timespec="seconds"),
        "command": " ".join(["python"] + sys.argv),
        "seed": args.seed,
        "scenarios": [scenario.name for scenario in chosen],
        "setups": setups,
        "git_commit": git("rev-parse", "HEAD"),
        "git_uncommitted_changes": None if status is None else bool(status),
    }
    (out / "run.json").write_text(json.dumps(info, indent=2) + "\n")

    config = out / "config"
    config.mkdir(exist_ok=True)
    shutil.copy(HERE / "config" / "platform.toml", config / "platform.toml")
    for spec_file in sorted({scenario.spec_file for scenario in chosen}):
        shutil.copy(HERE / spec_file, config / Path(spec_file).name)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", action="append", help="scenario name (repeatable); default: all")
    parser.add_argument("--setup", action="append", choices=runner.SETUPS, help="setup (repeatable); default: all")
    parser.add_argument("--seed", type=int, default=1, help="seed for the monitor's random jitter")
    parser.add_argument("--out", type=Path,
                        help="output folder; default: a new results/<date>_<time>/")
    args = parser.parse_args()

    platform = load_platform(HERE / "config" / "platform.toml")
    chosen = [scenarios.by_name(n) for n in args.scenario] if args.scenario else scenarios.SCENARIOS
    setups = args.setup or list(runner.SETUPS)

    started = datetime.now()
    out = args.out or new_run_folder(started)
    out.mkdir(parents=True, exist_ok=True)
    record_run(out, started, args, chosen, setups)
    if args.out is None:
        point_latest_to(out)
    print(f"writing results to {out}", flush=True)

    rows = []
    for scenario in chosen:
        results = []
        for setup in setups:
            print(f"running {scenario.name} / {setup} ...", flush=True)
            result = runner.run(scenario, setup, platform, HERE / "sim_root", seed=args.seed)
            results.append(result)
            rows.append((scenario.name, setup, runner.summarise(result)))

            stem = out / f"{scenario.name}-{setup}"
            Path(f"{stem}-events.txt").write_text("\n".join(result.framework.log.lines()) + "\n")
            write_trace(f"{stem}-trace.csv", result.framework.trace)
            write_trace(f"{stem}-overhead.csv", result.framework.overhead)

        user_limit = load_user_spec(scenario.spec_file, platform).user_limit
        plots.scenario_figure(results, platform, user_limit, out / f"{scenario.name}.png")

    table = summary_table(rows)
    text = "# Results\n\n" + table + "\n"
    if any(setup == "framework" for _, setup, _ in rows):
        text += "\n## Framework overhead\n\n" + OVERHEAD_NOTE + "\n\n" + overhead_table(rows) + "\n"
    (out / "summary.md").write_text(text)
    print()
    print(text)
    print(f"results written to {out}")


if __name__ == "__main__":
    main()
