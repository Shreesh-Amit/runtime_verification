# Results

| Scenario | Setup | Deadline misses | Best-effort work (CPU·s) | Platform throttling (s) | Peak temp (°C) | Violated properties |
|---|---|---|---|---|---|---|
| light | platform_only | camera 0/11800 (0.0 %), control 0/2360 (0.0 %) | 47.2 | 0.0 | 61.7 | none |
| light | fixed_cap | camera 0/11800 (0.0 %), control 0/2360 (0.0 %) | 47.2 | 0.0 | 61.7 | no_over_throttling |
| light | framework | camera 0/11800 (0.0 %), control 0/2360 (0.0 %) | 47.2 | 0.0 | 61.7 | none |
| heavy_phased | platform_only | camera 4996/25800 (19.4 %), control 1008/5160 (19.5 %) | 277.6 | 50.0 | 80.0 | contract_camera, contract_control, below_user_limit, reacts_to_heat, no_fast_heating |
| heavy_phased | fixed_cap | camera 0/25800 (0.0 %), control 0/5160 (0.0 %) | 187.6 | 0.0 | 73.7 | no_over_throttling |
| heavy_phased | framework | camera 0/25800 (0.0 %), control 0/5160 (0.0 %) | 195.2 | 0.0 | 72.8 | no_fast_heating |
| ambient_change | platform_only | camera 9056/23800 (38.1 %), control 1809/4760 (38.0 %) | 371.1 | 90.5 | 80.0 | contract_camera, contract_control, below_user_limit, reacts_to_heat, no_fast_heating |
| ambient_change | fixed_cap | camera 572/23800 (2.4 %), control 116/4760 (2.4 %) | 228.7 | 5.7 | 80.0 | contract_camera, contract_control, below_user_limit, no_fast_heating, no_over_throttling |
| ambient_change | framework | camera 0/23800 (0.0 %), control 0/4760 (0.0 %) | 226.0 | 0.0 | 73.7 | no_fast_heating |
| admission | platform_only | camera 6558/15800 (41.5 %), control 1324/3160 (41.9 %), vision 3306/7900 (41.8 %) | 117.9 | 65.7 | 80.0 | contract_camera, contract_control, contract_vision, below_user_limit, reacts_to_heat, no_fast_heating |
| admission | fixed_cap | camera 2764/15800 (17.5 %), control 555/3160 (17.6 %), vision 1390/7900 (17.6 %) | 68.9 | 27.6 | 80.0 | contract_camera, contract_control, contract_vision, below_user_limit, no_fast_heating, no_over_throttling |
| admission | framework | camera 0/15800 (0.0 %), control 0/3160 (0.0 %); rejected: vision | 81.3 | 0.0 | 72.6 | no_fast_heating |
| saturation | platform_only | camera 12197/23800 (51.2 %), control 2450/4760 (51.5 %) | 339.6 | 122.0 | 80.0 | contract_camera, contract_control, below_user_limit, reacts_to_heat, no_fast_heating |
| saturation | fixed_cap | camera 5320/23800 (22.4 %), control 1072/4760 (22.5 %) | 205.0 | 53.3 | 80.0 | contract_camera, contract_control, below_user_limit, no_fast_heating, no_over_throttling |
| saturation | framework | camera 3112/23800 (13.1 %), control 624/4760 (13.1 %) | 142.9 | 31.2 | 80.0 | contract_camera, contract_control, below_user_limit, no_fast_heating |

## Framework overhead

Cost of the framework itself, per monitor sample (nominally every 100 ms). Only the
framework setup is shown: it runs the whole loop. The baselines run steps 1 and 2 only.

- **CPU per sample**: thread CPU time of read + check + decide + act. Time the OS
  spends on other processes is not counted. **Wall** is elapsed time for the same steps.
- **CPU share**: total CPU time / time monitored, in % of one CPU.
- **Stored samples**: past (time, value) pairs held by the STL windows: the monitor's memory.
- Measured on the machine that ran the simulation, in Python, with the files on an
  ordinary filesystem. The simulator's own work (playing the kernel) and the recording
  of traces and logs are excluded. A slower board (e.g. a Raspberry Pi) will cost more,
  and some real thermal sensors are slow to read, so treat these as indicative.

| Scenario | Samples | CPU share (% of 1 CPU) | CPU per sample: mean / p99 / max (µs) | Wall p99 / max (µs) | Mean µs: read / check / decide / act | Peak stored samples |
|---|---|---|---|---|---|---|
| light | 1040 | 0.210 | 242 / 445 / 928 | 487 / 1149 | 208 / 29 / 4 / 1 | 355 |
| heavy_phased | 2260 | 0.218 | 251 / 566 / 867 | 582 / 931 | 213 / 31 / 4 / 3 | 358 |
| ambient_change | 2086 | 0.227 | 261 / 597 / 9646 | 606 / 9728 | 223 / 32 / 4 / 3 | 358 |
| admission | 1388 | 0.219 | 252 / 553 / 849 | 558 / 1018 | 217 / 30 / 4 / 2 | 355 |
| saturation | 2086 | 0.227 | 261 / 485 / 1287 | 531 / 1460 | 220 / 32 / 4 / 5 | 358 |
