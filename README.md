# HeatGuard

A temperature-aware queue for Linux laptops. Put `heatguard run --` in front of a build, test suite, render or coding agent. Open another terminal and use the same prefix. The commands share a small pool of slots.

One Python file. No daemon, root access, network calls or package install.

## Quick start

Use Linux with Python 3.10 or newer. Download [heatguard](https://github.com/dexedrne/heatguard/releases/latest/download/heatguard) and [SHA256SUMS](https://github.com/dexedrne/heatguard/releases/latest/download/SHA256SUMS) into the same directory. Review the script and run the following commands.

```sh
sha256sum -c SHA256SUMS
chmod +x heatguard
./heatguard status
./heatguard run -- python3 -c 'print("Ready")'
```

For example, run these in separate terminals in a project you trust. Adjust the path to HeatGuard if needed.

```sh
./heatguard run -- make -j2
./heatguard run -- python3 -m unittest
./heatguard status --watch
```

Use `./heatguard status --json` for a status bar or another script. Example output from a machine with an AMD sensor follows.

```json
{"sensor": "k10temp/Tctl", "celsius": 52.5, "allowed_cpus": 16}
```

## How a job starts

1. HeatGuard reads the hottest recognized CPU sensor. If the reading is missing or invalid, the command stays unstarted.
2. If this invocation sees 80°C or higher, it waits until three consecutive readings are at or below 70°C. Waiting jobs poll every two seconds.
3. An available slot lets the command start at nice level 10 or lower priority, with affinity limited to two logical CPUs by default. Existing CPU restrictions are respected.
4. The command replaces HeatGuard. Your terminal receives its output and exit status. No background watcher remains.

HeatGuard controls admission and initial CPU affinity. It does not pause, kill or dynamically throttle running jobs. Temperature can still rise during a job. The threshold values are scheduling preferences. Keep your normal firmware and OS thermal protections enabled.

## Tune the queue

```sh
./heatguard run --hot 75 --resume 65 --cpus 1 --jobs 1 --timeout 120 -- make -j1
```

| Option | Default | Behavior |
|---|---|---|
| `--hot` | 80 | Hold a waiting command at or above this reading in °C |
| `--resume` | 70 | Release after three cool samples at or below this reading in °C |
| `--cpus` | 2 | Maximum logical CPUs in the initial affinity mask |
| `--jobs` | 2 | Number of shared slots to consider, from 1 to 8 |
| `--timeout` | Unlimited | Seconds to wait for admission. Use 0 for a single check |

Use the same `--jobs` setting across terminals. Slot starting points are spaced across the allowed CPUs. Large requests can overlap. Wrap at one level only. A nested run in the same pool exits 75 if all slots are busy so it cannot wait forever on its parent. A symlink to the same cache counts as the same pool. The slot files live in `$XDG_CACHE_HOME/heatguard-slots` or `~/.cache/heatguard-slots`. Use a local filesystem and leave the files in place while jobs run. Empty files can remain after exit. Kernel locks determine occupancy. Slot selection has no FIFO guarantee.

This is for foreground jobs. The slot lock follows an inherited file descriptor. A program that closes unrelated descriptors can release it early, while a background descendant retaining it can hold it longer. Programs can change their own affinity. Limit worker counts separately when memory matters. Preserve any existing sandbox or site-specific launch wrapper.

## Sensors and errors

The tool recognizes AMD k10temp and zenpower Tctl/Tdie readings, Intel coretemp package and core readings, and selected Linux CPU thermal zones. It excludes generic ACPI, disk and GPU readings. Sensor values depend on the driver. See the kernel documentation for [k10temp](https://docs.kernel.org/hwmon/k10temp.html) and [coretemp](https://docs.kernel.org/hwmon/coretemp.html).

If a reading looks wrong or `status` fails, list every sensor HeatGuard considers. Thermal zones appear only when no recognized hwmon sensor exists.

```sh
./heatguard status --all
./heatguard status --all --json
```

Each entry shows the sensor name, its reading and the file it came from. A missing or invalid reading appears as `unavailable`, or `null` in JSON. In that case, or when no sensor is found, the command prints the list and exits 1. Such a reading also keeps `run` from starting a command. Example JSON output follows.

```json
{"sensors": [{"sensor": "k10temp/Tctl", "celsius": 52.5, "path": "/sys/class/hwmon/hwmon2/temp1_input"}]}
```

Before launch, exit code 75 means the wait limit expired or a nested run found no free slot, 1 means a sensor or OS error (including a lost sensor while waiting), 2 means invalid options, and 126 or 127 means the command was unavailable. Once launched, the command owns its exit code.

## Test

```sh
python3 -B -m unittest -v test_heatguard.py
```

Tests use simulated sensor readings and small local foreground processes. They do not stress the CPU.
