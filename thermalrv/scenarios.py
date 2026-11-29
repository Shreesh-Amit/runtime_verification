"""The experiments.

Each scenario is run under three setups (see runner.py):

    platform_only  no framework: only the platform's own throttling at 80 °C
    fixed_cap      every best-effort workload is capped at FIXED_CAP CPUs, always
    framework      the proposed framework

In every setup the same properties are monitored, so the verdicts can be compared.

Times are in seconds from the start of the run. Registered workloads start at
WARMUP (after admission control in the framework setup).
"""

from dataclasses import dataclass, field

from .simulator import steps

WARMUP = 2.0

# The fixed cap is tuned so that the heavy load at a 25 °C ambient settles just
# below the user's 75 °C limit (about 73.8 °C).
FIXED_CAP = 0.5

# Heat produced per unit of CPU. "render" is number-crunching code and heats the
# chip 1.5 times as much as "compress" at the same CPU usage. The framework does
# not know this: it estimates heat from CPU usage alone.
HEAT_FACTORS = {"compress": 1.0, "render": 1.5, "vision": 1.0}


@dataclass
class Scenario:
    name: str
    description: str
    duration: float
    demand: dict  # best-effort app name -> demand profile (function of time)
    spec_file: str = "specs/default.toml"
    ambient: object = field(default_factory=lambda: steps([(0, 25.0)]))
    background: object = field(default_factory=lambda: steps([(0, 0.05)]))


def _same_for_both(profile):
    return {"compress": profile, "render": profile}


SCENARIOS = [
    Scenario(
        name="light",
        description="Light best-effort load. The chip never gets hot, so the framework should not intervene.",
        duration=120,
        demand=_same_for_both(steps([(0, 0.2)])),
    ),
    Scenario(
        name="heavy_phased",
        description="Best-effort demand changes in phases: a short burst, a long heavy phase, "
                    "a medium phase, heavy again, then idle. Without the framework the chip "
                    "reaches 80 °C and the platform throttles every core.",
        duration=260,
        demand=_same_for_both(steps([
            (0, 0.1),     # idle
            (20, 1.0),    # short burst (10 s)
            (30, 0.1),    # idle
            (50, 1.0),    # long heavy phase
            (130, 0.5),   # medium
            (160, 1.0),   # heavy again
            (210, 0.1),   # idle: quotas should be restored
        ])),
    ),
    Scenario(
        name="ambient_change",
        description="Heavy load throughout. The room is cool (18 °C) for the first half and warm "
                    "(32 °C) for the second. A fixed cap tuned for 25 °C wastes capacity when "
                    "cool and overheats when warm.",
        duration=240,
        demand=_same_for_both(steps([(0, 0.1), (10, 1.0)])),
        ambient=steps([(0, 18.0), (120, 32.0)]),
    ),
    Scenario(
        name="admission",
        description="A third critical app, 'vision', asks to run on core 2. Together with the "
                    "other critical apps it would heat the chip above the user's limit on its "
                    "own, so the framework rejects it.",
        duration=160,
        spec_file="specs/admission.toml",
        demand={"render": steps([(0, 0.1), (10, 1.0)])},
        background=steps([(0, 0.15)]),
    ),
    Scenario(
        name="saturation",
        description="Heavy best-effort load while unregistered background load grows from 5 % "
                    "to 60 % of every core and later falls back. Throttling best-effort work "
                    "is no longer enough: the framework saturates and reports why.",
        duration=240,
        demand=_same_for_both(steps([(0, 0.1), (10, 1.0)])),
        background=steps([(0, 0.05), (60, 0.3), (90, 0.6), (180, 0.05)]),
    ),
]


def by_name(name):
    for scenario in SCENARIOS:
        if scenario.name == name:
            return scenario
    raise KeyError(f"unknown scenario {name!r}; choose from {[s.name for s in SCENARIOS]}")
