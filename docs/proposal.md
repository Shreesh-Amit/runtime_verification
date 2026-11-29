---
title: "User-configurable Runtime Verification Framework for Protecting Timing Contracts from Thermal Interference in Embedded Systems"
subtitle: "CS5628: Runtime Verification"
author: "Shreesh Amit C (112301046)"

geometry:
  - margin=0.5in

fontsize: 12pt
documentclass: article

colorlinks: true
linkcolor: blue
urlcolor: blue
citecolor: blue

header-includes:
  - \usepackage{float}
  - \floatplacement{figure}{H}
---

**Abstract:** Embedded Linux systems often run time-critical applications alongside compute-heavy ones. When the heavy workloads heat the chip past its throttling limit, the platform's thermal management (the kernel's thermal driver or the firmware) lowers the CPU frequency. On chips where all cores share one clock, this slows down every application. A critical application that did not cause the heat then misses its deadlines. Heat therefore acts as an interference channel between applications, which goes against the *freedom from interference* principle required by safety standards such as ISO 26262. The throttling limit is set by the vendor to protect the hardware, not the user's timing requirements, and the user cannot change it. I propose a runtime verification framework in which users declare timing contracts for their critical applications and write thermal properties in Signal Temporal Logic (STL). The framework monitors these properties at runtime. Before the throttling limit is reached, it throttles only the user-registered best-effort workloads causing the heat, so the critical applications keep running at full speed. The throttling adapts as workloads and conditions change, and the platform's own throttling remains the last line of defence for hardware safety. Users write properties as formulas rather than code, and the monitor runs as an ordinary user. Only a small separate component has the privileges to change system settings, and it accepts a fixed set of actions within safe limits. The framework will be evaluated in a software simulator.

## Motivation

The platform's throttling limit is a safety mechanism for the hardware. A stricter, user-defined limit is not needed for more safety. It is needed for **timing predictability**. Suppose a critical task needs 6 ms of computation every 10 ms at full frequency. If a background job heats the chip and the platform halves the frequency, the task now needs 12 ms and misses every deadline, even though it was not the cause of the heat. Acting *earlier* than the platform and *only* on the workloads producing the heat avoids this.

One might instead run the critical application on a core that is never throttled. This is not possible in general:

- on chips where all cores share one clock, such as the Raspberry Pi, there is no such core;
- heat spreads across the chip, so heavy work on one core warms its neighbours;
- many chips also have a chip-wide limit that slows every core, whatever clock it uses.

A simpler alternative is a fixed CPU cap on the heavy workloads. However, the right cap depends on the temperature, which changes at runtime. A fixed cap slows the heavy workloads even when the chip is cool. It may also be too weak when the room is hot or the workload is heavier, and then the platform throttles everything anyway. Runtime verification lets the framework throttle only when needed and only as much as needed. It also adds three things a plain threshold script does not:

- users state temporal properties (e.g. "within $x_3$ seconds") declaratively, without writing code;
- the robustness value of an STL property says how close the system is to a violation, so the framework can act before the violation happens;
- the monitor's verdicts record whether each contract actually held, which is evidence of correct behaviour.

## Design

### Workloads and contracts

The user registers each workload as one of two kinds:

- **Critical:** it has a timing contract: a period $P_i$ and a deadline $D_i$. Critical applications are never throttled by the framework.
- **Best-effort:** it has no timing contract. It runs at full speed when the chip is cool and may be throttled when heat puts a critical contract at risk. Examples are compilation, compression and batch jobs.

Each registered workload runs in its own *cgroup* (control group). A cgroup is a Linux kernel feature that groups processes and limits their resources. For example, the file `cpu.max` caps how much CPU time the group may use, and `cpuset.cpus` restricts which cores it may run on.

By default, the Linux scheduler moves processes between cores. The framework therefore pins workloads with `cpuset.cpus`:

- each critical application gets its own dedicated core, so it does not share a core with heavy work and keeps its cached data;
- each best-effort workload is pinned to its own core among the remaining ones, so its CPU usage and its heat can be attributed to that core exactly.

The framework controls **only registered workloads**. Everything else, such as system services, kernel threads and other users' processes, is *unregistered*. It is never touched and stays where Linux places it. Unregistered processes still produce heat, however, so the framework measures their load and takes it into account (see admission control below), but it has no way to reduce that load.

### Thermal zones and the throttling limit

Temperature is not a single global value. Linux exposes one temperature per *thermal zone*. Depending on the chip, this can be one sensor for the whole chip or one sensor per core. Let $T_c$ be the temperature of zone $c$.

Let $T_{thr}$ be the **throttling limit**: the temperature at which the platform first lowers the CPU frequency. On real hardware, several layers can throttle, and the one with the lowest limit acts first:

- the kernel, at a zone's *passive* trip point, if that zone is linked to a CPU cooling device;
- a thermal daemon such as `thermald`;
- the firmware or hardware, e.g. about 80 °C on a Raspberry Pi 4, or the CPU's maximum junction temperature on Intel chips.

$T_{thr}$ is therefore best confirmed by measurement: load the CPU and record the temperature at which its frequency first drops. It is configured by the system administrator, not by users. In general each zone can have its own limit. This work assumes identical cores on one chip that share **one clock and one limit $T_{thr}$**. Under this assumption, throttling starts as soon as the hottest zone reaches $T_{thr}$, and then every core slows down.

### Properties

Properties about avoiding throttling use the hottest zone, $T_{max} = \max_c T_c$. Properties about a rate of change are checked per zone. Also, $\mathit{rt}_i$ is the response time of critical application $i$, $u_{be}$ is the total CPU usage of registered best-effort workloads, and $q_{be}$ is their CPU quota.

1. Every critical contract holds: $\mathbf{G}\,(\mathit{rt}_i \le D_i)$, one property per critical application.
2. No zone exceeds the user's limit: $\mathbf{G}\,(T_{max} \le x_1)$, where $x_1 < T_{thr}$, so the framework acts before the platform does.
3. If any zone exceeds $x_2$, best-effort load falls within $x_3$ seconds: $\mathbf{G}\,\big(T_{max} > x_2 \rightarrow \mathbf{F}_{[0,x_3]}\,(u_{be} \le u_{low})\big)$.
4. No zone's temperature rises faster than $x_4$ °C/s for more than $x_5$ seconds: $\mathbf{G}\,\neg\,\mathbf{G}_{[0,x_5]}\,(\dot{T}_c > x_4)$, one property per zone $c$.
5. The framework does not throttle more than needed. If *all* zones stay below $x_{low}$ for $y$ seconds, the quota is restored within $z$ seconds: $\mathbf{G}\,\big(\mathbf{G}_{[0,y]}\,(T_{max} < x_{low}) \rightarrow \mathbf{F}_{[y,\,y+z]}\,(q_{be} = q_{max})\big)$.

These properties are examples and may change as the project progresses. They will be turned into monitors using the RTAMT Python library [2].

### Monitor

A single monitor process evaluates all properties: one property per critical application, plus the thermal properties. The properties are kept separate rather than merged into one large formula for three reasons:

- a merged formula gives one verdict, so it cannot say *which* contract was violated;
- critical applications run at different periods, so their response times arrive at different rates;
- applications can register and leave without the other properties being rebuilt.

The monitor reads each zone's temperature from `/sys/class/thermal/thermal_zoneN/temp`, in thousandths of a degree (48000 means 48.0 °C). These files are readable by any user. Each value is regenerated when read, so the monitor reopens the file for every reading. Sensors update at their own rate, from a few milliseconds to about a second, so sampling faster than that only returns repeated values.

The monitor is an ordinary process, so the operating system can delay it at any time. Other processes may be scheduled first, interrupts may arrive, or kernel threads may run. This is called *OS-induced jitter*. If the monitor intends to read the sensors every 100 ms, the actual reads may happen at 0, 100, 230 and 310 ms. A monitor that assumed exactly 100 ms between samples would get time-based properties wrong. In property 4, a 2 °C rise measured over the real 130 ms would be treated as a rise over 100 ms, which overstates the rate and can cause a false violation. Similarly, "within $x_3$ seconds" in property 3 would be counted in samples rather than in seconds. To avoid this, each reading is stamped with the actual time it was taken, from a monotonic clock, and the monitor evaluates the properties over these (time, value) pairs.

### Heat attribution

A temperature sensor reports how hot a *place* on the chip is, not which *process* made it hot, so the heat produced by each workload must be estimated. The framework uses each best-effort cgroup's CPU time, read from its `cpu.stat` file, as an estimate of its share of the heat. This is an approximation, because different code heats the chip differently: heavy number-crunching produces more heat than memory-bound code at the same CPU usage.

The framework does not need to identify a single culprit. With one shared clock, throttling depends on the total heat of the chip, and slowing down *any* best-effort workload cools it. The estimate only decides which workloads are slowed first, so that the chip cools with as little lost best-effort work as possible. *When* to act is decided from the temperatures themselves, through the robustness of the properties above.

### Adaptive throttling

The framework's only action is to lower or raise the `cpu.max` quota of best-effort cgroups. Global frequency reduction and idle injection are not used because they would also slow down the critical applications, which is the problem this framework is meant to solve. The control loop works as follows:

- **Tighten:** each property's robustness is normalised by its bound so that margins in °C and in milliseconds can be compared. When the smallest margin becomes small or negative, the total best-effort quota is reduced by a step. The reduction is shared among best-effort workloads in proportion to their CPU usage from `cpu.stat`.
- **Relax:** when the margin stays large for some time, the quota is raised gradually.
- **Hysteresis:** the tighten and relax thresholds are separate, and there is a minimum hold time, so the quota does not oscillate.

The decision is made in user space, but the kernel enforces it. Once a quota is written, the kernel's scheduler applies it strictly, and the throttled processes cannot exceed it or leave their cgroup. The guarantee is still *soft*. There is a reaction delay of one sampling interval plus scheduling delay, and if throttling is too weak or too late, the platform still throttles. This fits a soft real-time setting: the goal is fewer deadline misses, not a hard bound.

### When throttling is not enough

Each best-effort quota has a lower bound $q_{min} > 0$, so best-effort workloads are slowed down but never stopped completely. Once every registered best-effort workload is at $q_{min}$, the framework has no further action, because critical applications are never throttled and unregistered processes are not controlled. The framework then enters a **saturated** state:

- the monitor keeps evaluating every property. It does not stop or hide anything;
- if the temperature still rises, property 2 is reported as **violated** (negative robustness). If the platform then throttles, the affected critical contracts (property 1) are reported as violated too;
- each violation is logged with the framework's state at that moment ("saturated: all best-effort workloads at minimum") and the measured load of critical, best-effort and unregistered workloads. This shows *why* the violation happened, for example a hot environment or heavy unregistered load;
- once the temperature falls, the framework leaves the saturated state and relaxes the quotas as usual.

The verdict says *whether* a property held. The logged state says whether the framework could have prevented the violation.

### Multiple critical applications and admission control

Critical applications are never degraded. To keep this possible, the framework applies **admission control**. When a critical application registers, the framework estimates the steady-state temperature of every zone. The estimate assumes all critical applications run at full load, best-effort quotas are at their minimum, and the unregistered load stays at its currently measured level. If any zone's estimate exceeds $x_1$, the new application is rejected. Conditions can still change after admission, for example when the room gets hotter or unregistered load grows. Those cases are handled by the saturated state described above.

### Security and privileges

Changing cgroup quotas requires privileges, and running user-supplied monitors as the super-user would be a security risk. The design avoids this:

- **Specifications are data, not code.** Users submit STL formulas and contracts in a configuration file. The framework validates them before building the monitors: only known signals and registered applications may appear, and thresholds must lie below $T_{thr}$. No user code is ever executed.
- **The monitor is unprivileged.** It only reads files and sends requests.
- **A minimal privileged actuator** is the only component allowed to change settings. It accepts a fixed whitelist of actions (set a registered best-effort cgroup's quota) and clamps values to a safe range $[q_{min}, q_{max}]$. It rate-limits requests and refuses any action on a critical application's cgroup or on any process the user did not register. With cgroup v2 delegation, a user can be limited further to throttling only their own processes, so a malicious specification can at worst slow down its own author's workloads.
- **The monitor cannot starve or overheat the system.** It runs at a higher priority, outside the throttled cgroups, with its own CPU usage capped.
- **The framework fails safe.** If it crashes, the platform's own throttling still protects the hardware. The framework is critical for predictability, not for safety.

## Methodology

The framework will be built and evaluated in a software simulator written in Python. The simulator advances in discrete time steps and models:

- **Heat:** one thermal zone per core. Each core heats up from its own load and cools towards ambient, and heat also spreads between neighbouring cores: $T_{c,k+1} = T_{c,k} + \big(a\,P_{c,k} - b\,(T_{c,k} - T_{amb}) + \kappa \sum_{c' \ne c} (T_{c',k} - T_{c,k})\big)\,\Delta t$. Here $P_{c,k}$ is the power of core $c$, $T_{amb}$ is the ambient temperature, and $\kappa$ controls how much heat flows between cores. Because of this spreading, a best-effort workload can heat the core of a critical application without running on it.
- **Power:** the power of a core grows with its load and frequency, scaled by a heat factor for the workload running on it. Best-effort workloads are given different heat factors, e.g. one produces 1.5 times the heat of another at the same CPU usage. The CPU-usage estimate from `cpu.stat` is therefore imperfect in the simulator too, as it would be on real hardware.
- **Platform throttling:** all cores share one clock and one limit $T_{thr}$ (e.g. 80 °C, as on a Raspberry Pi 4). When any core reaches $T_{thr}$, the frequency of all cores drops to a fixed fraction until every core falls below a lower threshold.
- **Critical applications:** periodic tasks whose execution time is $C_i / f$ at relative frequency $f$. Each one is pinned to its own core, so the only interference between applications is thermal.
- **Best-effort applications:** registered workloads, pinned to the remaining cores, with a CPU demand that changes over time in phases (idle, burst, medium, heavy). Their actual usage is the smaller of their demand and their quota.
- **Unregistered background load:** a small, uncontrolled load that stands in for system services. The framework sees its heat but cannot throttle it.

The simulator writes temperatures and trip points in the same file layout as `/sys/class/thermal`, and quotas and CPU usage in the same layout as the cgroup files `cpu.max` and `cpu.stat`, all under a separate root folder. Each value is written to a temporary file and then renamed into place, so the monitor never reads a half-written number. The root folder is a setting of the monitor and actuator (`/` on real Linux, the simulator's folder otherwise), so they use the same code in both cases. The simulator can also add random delays to the monitor's sampling to test robustness to OS-induced jitter.

## Evaluation

Each scenario runs with two critical applications and two best-effort applications under three setups:

| Setup | Expected result |
|---|---|
| Platform throttling only | Critical applications miss deadlines once the chip reaches $T_{thr}$ |
| Fixed cgroup cap (tuned for normal ambient) | Best-effort work is always slowed, even when cool; it may still overheat when ambient rises |
| Proposed framework | Best-effort work is throttled only when needed; critical contracts hold |

The scenarios are:

- **Light load (control):** the chip never gets hot. The framework should not intervene.
- **Heavy, phased load:** the parameters are chosen so that critical contracts hold at full frequency and break under platform throttling (e.g. $C_i = 6$ ms, $D_i = 10$ ms, halved frequency). Without this, the test would show nothing.
- **Ambient step:** the ambient temperature rises partway through, which shows where a fixed cap fails.
- **Admission control:** a critical application that would overheat the chip on its own is rejected.
- **Saturation:** the unregistered background load grows until throttling best-effort workloads is no longer enough. The framework should enter the saturated state and report the violations with their cause.

The metrics are deadline misses per critical application, best-effort work completed, time spent under platform throttling, peak temperature, and the property verdicts. The framework's own cost is also reported: its CPU time per sample (mean, 99th percentile and maximum), its share of one CPU, how that time splits between reading, checking, deciding and acting, and the number of past samples its STL windows hold. The main figure shows three panels on a shared time axis: (a) best-effort demand against its allocated quota, to show the limit following the workload pattern; (b) temperature with the user limit and $T_{thr}$; (c) critical response times against their deadlines.

## Limitations and future work

The results are only as accurate as the thermal model, which is linear and uses a simple model of heat spreading between cores. The framework assumes one shared clock and one throttling limit for all cores. It addresses thermal interference only. Other ways in which one application can slow another remain out of scope: shared caches and memory bandwidth, a power budget shared between cores (which can lower a core's frequency without any throttling), and OS-induced jitter. Heat attribution from CPU usage is an approximation, and the framework gives soft guarantees only.

Future work includes:

- deployment on real hardware such as a Raspberry Pi, with real cgroups;
- allowing several best-effort workloads to share a core, with the core split between them as the Linux scheduler does, or letting them run on any of the remaining cores; the latter gives up exact per-core attribution of usage and heat;
- chips with a separate clock per core cluster, where the framework could first *move* best-effort workloads away from the critical applications' cluster and throttle them only if that is not enough;
- better heat attribution, either by learning each workload's heat per unit of CPU from past temperature data or by using hardware energy counters such as Intel RAPL.

## References

1. ISO 26262-6:2018, *Road vehicles — Functional safety — Part 6: Product development at the software level* (freedom from interference).
2. D. Ničković and T. Yamaguchi, "RTAMT: Online Robustness Monitors from STL," *ATVA*, 2020.
