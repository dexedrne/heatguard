# HeatGuard

A job queue for Linux laptops that run hot. Put `heatguard run --` in front of a build, a test run or a coding agent. It waits until the CPU has cooled down and a slot is free, then starts the command at low priority on two CPUs.

One Python file. No daemon, no root, nothing to install. You need Linux and Python 3.10 or newer.

```sh
git clone https://github.com/dexedrne/heatguard.git
cd heatguard
./heatguard status
./heatguard run -- python3 -c 'print("Ready")'
```

`status` prints your CPU temperature. If it can't find a sensor, HeatGuard won't start jobs on that machine.

To use it in your own projects, copy it to a folder on your PATH and use the same prefix in every terminal. They share the slots.

```sh
mkdir -p ~/.local/bin && cp heatguard ~/.local/bin/
heatguard run -- make -j2
heatguard run --hot 75 --resume 65 --cpus 4 -- make test
heatguard status --watch
```

## Tune the queue

- `--hot 80`, `--resume 70`: at 80°C a job waits until three readings in a row are at 70°C or lower. These are the defaults.
- `--cpus 2`: the most CPUs one job gets, 2 by default.
- `--jobs 2`: how many jobs run at once, 2 by default. Use the same number in every terminal.
- `--timeout 120`: give up after two minutes and exit 75. Without it, a job waits as long as it takes.

It only decides when a job starts. It doesn't slow down or stop a running job, so keep your normal thermal protection on.

[docs/details.md](docs/details.md) covers sensors, exit codes, JSON output and how the slots work.

For a one-time check of memory and disk, or a list of jobs, use `agent-run` and `agent-batch` from [agent-tools](https://github.com/dexedrne/agent-tools). To lower the clocks of a hot AMD laptop, see [ryzen-tiers](https://github.com/dexedrne/ryzen-tiers).

Tests: `python3 -B -m unittest -v`. They use made-up sensor readings and don't stress the CPU.

MIT, see [LICENSE](LICENSE).
