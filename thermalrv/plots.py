"""One figure per scenario: the three setups side by side, three panels each.

    (a) best-effort CPU: total demand vs total allocated quota
    (b) hottest zone temperature, with the user limit and the platform's
        throttling limit; shaded where the platform throttled
    (c) critical response times divided by their deadlines (above 1 = missed)
"""

import math

import matplotlib

matplotlib.use("Agg")  # draw to files, no window
import matplotlib.pyplot as plt  # noqa: E402

# Colours from the reference palette: categorical slots in fixed order,
# text greys, and the "critical" status red for the platform limit.
SERIES = ["#257de0", "#f47230", "#00b894"]
TEXT, TEXT_2, GRID = "#191919", "#666666", "#e6e6e6"
CRITICAL = "#dc3c3d"
THROTTLE_SHADE = "#fbe3e3"

SETUP_TITLES = {
    "platform_only": "Platform throttling only",
    "fixed_cap": "Fixed cap",
    "framework": "Proposed framework",
}


def _style(ax):
    ax.grid(True, color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(TEXT_2)
    ax.tick_params(colors=TEXT_2, labelsize=8)


def _throttled_spans(history):
    """(start, end) times where the platform was throttling."""
    spans, start = [], None
    for row in history:
        if row["throttled"] and start is None:
            start = row["t"]
        elif not row["throttled"] and start is not None:
            spans.append((start, row["t"]))
            start = None
    if start is not None:
        spans.append((start, history[-1]["t"]))
    return spans


def scenario_figure(results, platform, user_limit, path):
    """results: list of RunResult for one scenario, in setup order."""
    fig, axes = plt.subplots(3, len(results), figsize=(5 * len(results), 8.5),
                             sharex=True, sharey="row", squeeze=False)
    scenario = results[0].scenario

    for col, result in enumerate(results):
        history = result.simulator.history
        t = [row["t"] for row in history]
        be = result.simulator.best_effort
        critical = [app for app in result.simulator.critical if app.name in result.admitted]
        ax_cpu, ax_temp, ax_rt = axes[:, col]
        for ax in axes[:, col]:
            _style(ax)
        ax_cpu.set_title(SETUP_TITLES[result.setup], color=TEXT, fontsize=11, loc="left")

        # (a) Best-effort demand vs quota.
        demand = [sum(row[f"demand_{app.name}"] for app in be) for row in history]
        quota = [sum(min(row[f"quota_{app.name}"], 1.0) for app in be) for row in history]
        ax_cpu.plot(t, demand, color=TEXT_2, linewidth=1.5, linestyle="--", label="demand")
        ax_cpu.plot(t, quota, color=SERIES[0], linewidth=2, label="allocated quota")
        ax_cpu.set_ylim(0, len(be) * 1.1)

        # (b) Temperature.
        for start, end in _throttled_spans(history):
            ax_temp.axvspan(start, end, color=THROTTLE_SHADE, linewidth=0)
        ax_temp.plot(t, [row["T_max"] for row in history], color=SERIES[0], linewidth=2,
                     label="hottest zone")
        ax_temp.axhline(platform.throttle_limit, color=CRITICAL, linewidth=1, linestyle="--")
        ax_temp.axhline(user_limit, color=TEXT_2, linewidth=1, linestyle="--")
        ax_temp.text(t[-1], platform.throttle_limit + 0.5, f"platform limit {platform.throttle_limit:g} °C",
                     ha="right", va="bottom", fontsize=7, color=TEXT)
        ax_temp.text(t[-1], user_limit + 0.5, f"user limit {user_limit:g} °C",
                     ha="right", va="bottom", fontsize=7, color=TEXT)

        # (c) Response time / deadline for each admitted critical app.
        for i, app in enumerate(critical):
            ratio = [row[f"rt_{app.name}"] / app.deadline_ms if row[f"rt_{app.name}"] is not None
                     else math.nan for row in history]
            ax_rt.plot(t, ratio, color=SERIES[i], linewidth=1.5, label=app.name)
        ax_rt.axhline(1.0, color=CRITICAL, linewidth=1, linestyle="--")
        ax_rt.text(t[-1], 1.03, "deadline", ha="right", va="bottom", fontsize=7, color=TEXT)
        ax_rt.set_xlabel("time (s)", color=TEXT_2, fontsize=9)
        rejected = [app.name for app in result.simulator.critical if app.name not in result.admitted]
        if rejected:
            ax_rt.text(0.01, 0.97, "rejected by admission control: " + ", ".join(rejected),
                       transform=ax_rt.transAxes, va="top", fontsize=7, color=TEXT)

    axes[0, 0].set_ylabel("best-effort CPU (CPUs)", color=TEXT_2, fontsize=9)
    axes[1, 0].set_ylabel("temperature (°C)", color=TEXT_2, fontsize=9)
    axes[2, 0].set_ylabel("response time / deadline", color=TEXT_2, fontsize=9)
    axes[2, 0].set_ylim(0, 2.2)

    # One legend per row, on the first column, where the lines leave space.
    for row, place in enumerate(("center right", "lower right", "upper left")):
        handles, labels = axes[row, 0].get_legend_handles_labels()
        if row == 1:
            handles.append(plt.Rectangle((0, 0), 1, 1, color=THROTTLE_SHADE))
            labels.append("platform throttling")
        if len(handles) >= 2:
            axes[row, 0].legend(handles, labels, fontsize=7, frameon=False, loc=place,
                                labelcolor=TEXT)

    fig.suptitle(f"{scenario.name}: {scenario.description}", x=0.01, ha="left",
                 fontsize=10, color=TEXT, wrap=True)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(path, dpi=130)
    plt.close(fig)
