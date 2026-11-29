"""thermalrv: runtime verification of timing contracts under thermal interference.

Modules, in the order data flows through them:

    simulator.py   the simulated board: cores that heat up, platform throttling, workloads
    files.py       the file layout shared by the simulator and the framework (sysfs, cgroups)
    signals.py     reads those files and turns them into monitor signals (T_max, u_be, ...)
    stl.py         a small past-time STL language: parser and online evaluator
    monitor.py     the properties being checked, with their verdicts
    controller.py  decides best-effort CPU quotas from the monitor's margins
    actuator.py    the only component allowed to write cgroup limits
    admission.py   decides whether a new critical application may be started
    framework.py   ties signals, monitor, controller and actuator together
    spec.py        loads and validates the user specification and platform configuration
    scenarios.py   the experiments
    runner.py      runs one scenario under one setup
"""
