"""The file layout shared by the simulator and the framework.

The framework talks to the system only through files, exactly as it would on a
real Linux machine:

    <root>/sys/class/thermal/thermal_zone<N>/temp
        Temperature of zone N in millidegrees Celsius ("48000" means 48.0 °C).
    <root>/sys/class/thermal/thermal_zone<N>/trip_point_0_temp
        The platform's throttling limit for zone N, also in millidegrees.
    <root>/sys/fs/cgroup/<group>/cpu.max
        CPU limit of a cgroup: "<quota_us> <period_us>". "50000 100000" means
        the group may use 50 ms of CPU time every 100 ms, i.e. half a CPU.
    <root>/sys/fs/cgroup/<group>/cpu.stat
        CPU time the group has used so far: "usage_usec <microseconds>".
    <root>/run/rtguard/<app>/response_times
        One response time in milliseconds per line, appended by a critical
        application each time it finishes a job. Unlike the files above, this
        is not a kernel interface: the kernel does not know an application's
        jobs or deadlines, so each critical application must measure and
        write its own response times. The file is a convention of this
        framework.

On real Linux the root is "/". In the simulator it is a folder such as
"sim_root/heavy_phased-framework", so the same framework code works in both cases.
"""

import os
from pathlib import Path

# cgroup v2 measures cpu.max quotas over this period by default (100 ms).
CPU_PERIOD_US = 100_000

# Registered workloads get their cgroups under this parent group.
REGISTERED_PARENT = "rtguard"

# Unregistered system services live here (as with systemd on real Linux).
BACKGROUND_GROUP = "system.slice"


class Layout:
    """Builds the paths of all the files above, under one root folder."""

    def __init__(self, root):
        self.root = Path(root)

    def zone_dir(self, zone):
        return self.root / "sys" / "class" / "thermal" / f"thermal_zone{zone}"

    def cgroup_dir(self, group):
        return self.root / "sys" / "fs" / "cgroup" / group

    def workload_cgroup(self, name):
        """The cgroup of a registered workload, e.g. rtguard/compress."""
        return self.cgroup_dir(f"{REGISTERED_PARENT}/{name}")

    def response_log(self, app):
        return self.root / "run" / "rtguard" / app / "response_times"


def write_atomic(path, text):
    """Write a file so that a reader never sees it half-written.

    The text goes to a temporary file first, which is then renamed over the
    real file. A rename is atomic: a reader sees either the old file or the
    new one, never a mix.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def read_text(path):
    return Path(path).read_text().strip()


# --- Converting between file contents and numbers -------------------------

def format_millidegrees(celsius):
    return f"{round(celsius * 1000)}\n"


def parse_millidegrees(text):
    return int(text) / 1000.0


def format_cpu_max(cpus):
    """A quota in CPUs (0.5 = half a CPU) as cpu.max text."""
    return f"{round(cpus * CPU_PERIOD_US)} {CPU_PERIOD_US}\n"


def parse_cpu_max(text):
    """cpu.max text as a quota in CPUs. "max" means no limit."""
    quota, period = text.split()
    if quota == "max":
        return float("inf")
    return int(quota) / int(period)


def format_cpu_stat(usage_usec):
    return f"usage_usec {int(usage_usec)}\n"


def parse_cpu_stat(text):
    """Return usage_usec from cpu.stat text (the other fields are ignored)."""
    for line in text.splitlines():
        key, value = line.split()
        if key == "usage_usec":
            return int(value)
    raise ValueError("cpu.stat has no usage_usec line")
