"""Loading and validating the two configuration files.

platform.toml   written by the system administrator: the chip, its throttling
                limit, the thermal model and the framework's tuning.
                Users cannot change it.
<user>.toml     written by a user: which workloads are critical and which are
                best-effort, the user's temperature limit, and the properties
                to monitor.

The user's file is data, never code. Everything in it is checked here before the
framework uses it, and anything unexpected is refused with a SpecError.
"""

import re
import tomllib
from dataclasses import dataclass, field

from . import stl
from .stl import SpecError

NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
MAX_WORKLOADS = 16
MAX_PROPERTIES = 20
RESERVED = {"below_user_limit", "heading_below_limit"}  # names of the framework's own guards


# --- Platform configuration (administrator) ----------------------------------

@dataclass
class ThermalModel:
    """How the board heats up; see Simulator.step for the equation."""
    heat_gain: float         # a: °C per second per unit of power
    cooling: float           # b: 1/s, cooling towards ambient
    coupling: float          # kappa: 1/s, heat flow between cores
    idle_power: float        # power drawn by an idle core
    ambient_estimate: float  # °C, used by admission control


@dataclass
class ActuatorConfig:
    q_min: float         # lowest quota a best-effort workload can get, in CPUs
    q_max: float         # highest quota, in CPUs
    min_interval: float  # s, at most one change per cgroup in this time


@dataclass
class ControllerConfig:
    sample_period: float   # s, nominal time between monitor samples
    tighten_margin: float  # cut quotas when the smallest margin is below this
    relax_margin: float    # raise quotas when the smallest margin stays above this
    cut_fraction: float    # each cut sets a quota to (1 - cut_fraction) * current usage
    relax_step: float      # each relax step adds this much quota, in CPUs
    tighten_hold: float    # s, minimum time between two quota changes
    relax_hold: float      # s, margin must stay high this long before relaxing


@dataclass
class Platform:
    n_cores: int
    throttle_limit: float  # T_thr: the platform starts throttling here (°C)
    thermal: ThermalModel
    actuator: ActuatorConfig
    controller: ControllerConfig


def load_platform(path):
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return Platform(
        n_cores=int(data["chip"]["n_cores"]),
        throttle_limit=float(data["chip"]["throttle_limit"]),
        thermal=ThermalModel(**data["thermal_model"]),
        actuator=ActuatorConfig(**data["actuator"]),
        controller=ControllerConfig(**data["controller"]),
    )


# --- User specification ----------------------------------------------------------

@dataclass
class CriticalSpec:
    """A critical application and its timing contract."""
    name: str
    core: int
    wcet_ms: float      # worst-case execution time of one job at full frequency
    period_ms: float    # a new job is released every period
    deadline_ms: float  # each job must finish within this time of its release

    @property
    def utilisation(self):
        """Fraction of its core it uses at full frequency."""
        return self.wcet_ms / self.period_ms


@dataclass
class BestEffortSpec:
    name: str
    core: int


@dataclass
class PropertySpec:
    """A user-written property.

    guard = False: only checked, the verdict is reported ("audit").
    guard = True:  also drives throttling. Its robustness divided by `scale`
                   is one of the margins the controller looks at.
    """
    name: str
    formula: str
    guard: bool = False
    scale: float = 1.0


@dataclass
class UserSpec:
    user_limit: float  # x1: keep every zone below this (°C)
    critical: list = field(default_factory=list)
    best_effort: list = field(default_factory=list)
    properties: list = field(default_factory=list)

    def signal_names(self, n_cores):
        """Every signal a formula may use. See signals.py for their meaning."""
        names = {"T_max", "dT_max", "T_ahead", "u_crit", "u_be", "q_be", "u_bg"}
        names |= {f"T_{core}" for core in range(n_cores)}
        names |= {f"rt_{app.name}" for app in self.critical}
        return names


def _check(condition, message):
    if not condition:
        raise SpecError(message)


def load_user_spec(path, platform):
    """Load a user specification and check every field. Raises SpecError."""
    with open(path, "rb") as f:
        data = tomllib.load(f)

    allowed_keys = {"user_limit", "critical", "best_effort", "property"}
    unknown = set(data) - allowed_keys
    _check(not unknown, f"unknown settings: {', '.join(sorted(unknown))}")

    spec = UserSpec(user_limit=float(data["user_limit"]))
    _check(
        spec.user_limit < platform.throttle_limit,
        f"user_limit ({spec.user_limit:g} °C) must be below the platform's "
        f"throttling limit ({platform.throttle_limit:g} °C)",
    )

    for entry in data.get("critical", []):
        app = CriticalSpec(
            name=entry["name"], core=int(entry["core"]),
            wcet_ms=float(entry["wcet_ms"]), period_ms=float(entry["period_ms"]),
            deadline_ms=float(entry["deadline_ms"]),
        )
        _check(0 < app.wcet_ms <= app.deadline_ms <= app.period_ms,
               f"{app.name}: need 0 < wcet_ms <= deadline_ms <= period_ms")
        spec.critical.append(app)

    for entry in data.get("best_effort", []):
        spec.best_effort.append(BestEffortSpec(name=entry["name"], core=int(entry["core"])))

    workloads = spec.critical + spec.best_effort
    _check(0 < len(workloads) <= MAX_WORKLOADS, f"need between 1 and {MAX_WORKLOADS} workloads")
    names = [w.name for w in workloads]
    _check(len(set(names)) == len(names), "workload names must be unique")
    for w in workloads:
        _check(NAME.match(w.name), f"{w.name!r}: names must be lowercase letters, digits or _")
        _check(0 <= w.core < platform.n_cores, f"{w.name}: core {w.core} does not exist")
    cores = [w.core for w in workloads]
    # In this version every registered workload is pinned to its own core.
    _check(len(set(cores)) == len(cores), "every workload needs its own core")

    signals = spec.signal_names(platform.n_cores)
    entries = data.get("property", [])
    _check(len(entries) <= MAX_PROPERTIES, f"at most {MAX_PROPERTIES} properties")
    for entry in entries:
        prop = PropertySpec(
            name=entry["name"], formula=entry["formula"],
            guard=bool(entry.get("guard", False)), scale=float(entry.get("scale", 1.0)),
        )
        _check(NAME.match(prop.name), f"{prop.name!r}: names must be lowercase letters, digits or _")
        _check(prop.scale > 0, f"{prop.name}: scale must be positive")
        _check(not prop.name.startswith("contract_") and prop.name not in RESERVED,
               f"{prop.name}: this name is reserved for the framework's own properties")
        try:
            stl.parse(prop.formula, signals)  # only to validate; monitor.py parses again
        except SpecError as error:
            raise SpecError(f"property {prop.name}: {error}") from None
        spec.properties.append(prop)

    return spec
