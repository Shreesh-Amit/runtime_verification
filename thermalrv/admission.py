"""Admission control: may a new critical application be started?

Critical applications are never throttled, so their heat must fit within the
user's limit on its own. When an application registers, we estimate the
temperature every zone would settle at (the "steady state") if

- every admitted critical application, plus the new one, used its full
  worst-case share of its core (wcet / period),
- every best-effort workload were throttled to its minimum quota,
- the unregistered background load stayed at its measured level,
- the room stayed at the administrator's ambient estimate.

If any zone would settle above the user's limit, the application is rejected.

Steady state means the temperature no longer changes, i.e. dT_c/dt = 0 for
every core c in the heat equation of simulator.py:

    0 = a * P_c - b * (T_c - T_amb) + kappa * sum over others (T_other - T_c)

That is one linear equation per core, solved here with numpy.
"""

import numpy as np


def steady_state(model, n_cores, power):
    """Temperatures at which every core stops heating up, for a fixed power per core.

    Rearranging the equation above:
        (b + kappa * (n - 1)) * T_c - kappa * sum over others T_other = a * P_c + b * T_amb
    """
    a, b, kappa = model.heat_gain, model.cooling, model.coupling
    matrix = np.full((n_cores, n_cores), -kappa)
    np.fill_diagonal(matrix, b + kappa * (n_cores - 1))
    right = a * np.asarray(power) + b * model.ambient_estimate
    return np.linalg.solve(matrix, right)


def admit(spec, platform, background_cpus, log, t):
    """Decide which critical applications may start. Returns their names.

    Applications are considered in the order of the spec; each admitted one
    becomes part of the load the next one is checked against.
    background_cpus is the measured unregistered load, in CPUs in total.
    """
    model, n = platform.thermal, platform.n_cores
    base = [model.idle_power + background_cpus / n] * n  # spread over all cores
    for app in spec.best_effort:
        base[app.core] += platform.actuator.q_min  # heat factor unknown: assume 1

    admitted = []
    for app in spec.critical:
        power = list(base)
        for other in admitted + [app]:
            power[other.core] += other.utilisation
        hottest = float(max(steady_state(model, n, power)))
        if hottest <= spec.user_limit:
            admitted.append(app)
            log.add(t, "admission", f"admitted {app.name}: estimated hottest zone {hottest:.1f} °C")
        else:
            log.add(t, "admission",
                    f"rejected {app.name}: estimated hottest zone {hottest:.1f} °C "
                    f"> user limit {spec.user_limit:g} °C")
    return [app.name for app in admitted]
