"""Run the experiments and write the results.

    python run.py                                  every scenario, every setup
    python run.py --scenario heavy_phased          one scenario
    python run.py --scenario light --setup framework

Output, in results/:
    summary.md                       one table comparing all runs
    <scenario>.png                   the three setups side by side
    <scenario>-<setup>-events.txt    what the framework logged (admissions, state changes, violations)
    <scenario>-<setup>-trace.csv     every monitor sample: signals, robustness, controller state
"""

import argparse
import csv
from pathlib import Path

from thermalrv import plots, runner, scenarios
from thermalrv.spec import load_platform, load_user_spec

HERE = Path(__file__).parent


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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", action="append", help="scenario name (repeatable); default: all")
    parser.add_argument("--setup", action="append", choices=runner.SETUPS, help="setup (repeatable); default: all")
    parser.add_argument("--seed", type=int, default=1, help="seed for the monitor's random jitter")
    parser.add_argument("--out", type=Path, default=HERE / "results")
    args = parser.parse_args()

    platform = load_platform(HERE / "config" / "platform.toml")
    chosen = [scenarios.by_name(n) for n in args.scenario] if args.scenario else scenarios.SCENARIOS
    setups = args.setup or list(runner.SETUPS)
    args.out.mkdir(parents=True, exist_ok=True)

    rows = []
    for scenario in chosen:
        results = []
        for setup in setups:
            print(f"running {scenario.name} / {setup} ...", flush=True)
            result = runner.run(scenario, setup, platform, HERE / "sim_root", seed=args.seed)
            results.append(result)
            rows.append((scenario.name, setup, runner.summarise(result)))

            stem = args.out / f"{scenario.name}-{setup}"
            Path(f"{stem}-events.txt").write_text("\n".join(result.framework.log.lines()) + "\n")
            write_trace(f"{stem}-trace.csv", result.framework.trace)

        user_limit = load_user_spec(scenario.spec_file, platform).user_limit
        plots.scenario_figure(results, platform, user_limit, args.out / f"{scenario.name}.png")

    table = summary_table(rows)
    (args.out / "summary.md").write_text("# Results\n\n" + table + "\n")
    print()
    print(table)


if __name__ == "__main__":
    main()
