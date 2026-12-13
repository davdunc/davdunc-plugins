---
name: oom-triage
description: >-
  Triage a Linux out-of-memory event on a systemd host running Podman (Fedora first; also CentOS Stream, AlmaLinux, RHEL, Debian, Ubuntu). Linux only: it checks the OS first and stops on FreeBSD or anything else. Reads the kernel OOM-killer lines, separates the victims (small processes killed first because of a high oom_score_adj) from the real memory hog, maps the hog's cgroup to its Podman container or quadlet, explains why systemd-oomd did or didn't act, and caps the container so the next spike is killed inside the container instead of taking the desktop down. Use when the user says the desktop crashed or logged them out, apps vanished, the machine froze, "OOM", "oom-killer", "Out of memory: Killed process", a memory spike, or pastes kernel OOM journal lines.
argument-hint: "[since, e.g. today | '2026-12-13 00:00' | -b -1]"
allowed-tools: Bash Read Grep
---

# OOM triage (Linux + Podman)

**Linux only.** It relies on journalctl, cgroups v2, systemd and Podman. Step 1 checks
the OS and stops anywhere else.

Find what actually ate the memory, prove it, and fence it in. The usual story on a
desktop host: the kernel's global OOM killer picks off a dozen tiny desktop processes
first (GNOME services, Electron apps, `dbus-broker`), the session falls over, and only
then does it reach the real hog, often a process in a Podman container.

## Ground rules

- Steps 1 to 5 only read. Run them freely, or hand them to the user as one paste.
- Steps 6 and 7 change things (container limits, a quadlet file, packages, logging config).
  Show the exact change and get the user's yes before applying it, and never stop,
  restart or remove a container or service without that yes.
- Rootless containers belong to a user. Run `podman` as that user (no `sudo`), or
  you'll be looking at root's (empty) container list.
- Time window: use `$ARGUMENTS` if given, else `--since today`. If the host was
  rebooted after the event, use `-b -1` (previous boot) instead of `--since`.

## 1. Check the OS

```bash
case "$(uname -s)" in
  Linux)   . /etc/os-release; echo "$ID $VERSION_ID" ;;
  FreeBSD) freebsd-version -ku ;;
  *)       uname -sr ;;
esac
```

- **Linux:** note the distro ID and carry on. Don't assume distro paths anywhere below;
  discover them from the system as each step shows.
- **FreeBSD:** stop. This skill doesn't apply: there's no journalctl, cgroups, Podman or
  atop. Tell the user that kills show in `/var/log/messages` as
  `pid … (name), jid …, uid …, was killed: …` (for example `out of swap space`), and that
  jails are capped with `rctl` (which needs `kern.racct.enable=1` at boot).
- **Anything else:** report the `uname -sr` output and stop.

## 2. Confirm it was a kernel OOM, and what kind

```bash
journalctl -k --since today --no-pager -o short-iso \
  | grep -E 'invoked oom-killer|oom-kill:constraint|Out of memory: Killed process'
```

Read the `oom-kill:constraint=` line of each event:

| Field | Meaning |
|-------|---------|
| `CONSTRAINT_NONE` + `global_oom` | The whole host ran out of RAM and swap. Anything on the box was fair game. |
| `CONSTRAINT_MEMCG` | A cgroup hit its own limit (for example a container's `--memory`). Only that cgroup was touched. This is the outcome you want after the fix. |
| `task_memcg=` | The cgroup of the process that was killed. This is what maps a kill to a container or app. |

If nothing matches, it wasn't the kernel OOM killer. Check systemd-oomd instead (step 5),
and `coredumpctl list --since today` for crashes.

## 3. Separate the victims from the hog

The kernel scores each process roughly as `(rss + swap + page tables)` plus
`oom_score_adj × (RAM + swap) / 1000`. An adj of 200 to 300, common for desktop session
services and Electron apps, adds 20 to 30% of all memory to a process's score. That's why
a 2 MB `gsd-*` process gets killed before a 1.8 GB Python process at adj 100.

Kill list, with the size each victim actually freed:

```bash
journalctl -k --since today --no-pager -o cat \
  | grep 'Out of memory: Killed process' \
  | sed -E 's/.*Killed process ([0-9]+) \(([^)]*)\).*anon-rss:([0-9]+)kB.*oom_score_adj:(-?[0-9]+).*/\3 kB anon  adj=\4  \2 (pid \1)/'
```

Biggest processes at the moment of the first kill, from the kernel's own task dump
(pages × 4 KiB, resident plus swapped):

```bash
journalctl -k --since today --no-pager -o cat | awk '
/\[ *pid *\]/ { n++; next }
n==1 && /^\[ *[0-9]+\]/ {
  sub(/^\[ */,""); sub(/\]/,"")
  printf "%8.0f MiB  pid=%-7s adj=%-5s %s\n", ($5+$(NF-2))*4/1024, $1, $(NF-1), $NF
}' | sort -rn | head -10
```

How to call it:

- **Victims:** anon-rss of a few hundred kB to a few MB, adj 200 to 300. Collateral damage.
- **Hog:** the top of the task-dump list, usually hundreds of MB to GB of anon memory.
  It's often the *last* process killed; the storm stops right after it goes.
- If the task dump is missing, `vm.oom_dump_tasks` is off (`sysctl vm.oom_dump_tasks`).
  Fall back to the largest anon-rss in the kill list.

## 4. Map the hog to its container

Pull the hog's cgroup from its `oom-kill:constraint` line (`task_memcg=`):

| cgroup path contains | It is |
|----------------------|-------|
| `user@<uid>.service/user.slice/libpod-<id>.scope` | Rootless Podman container (`podman run`) |
| `machine.slice/libpod-<id>.scope` | Rootful Podman container |
| `<name>.service/libpod-payload-<id>` | Container run by a quadlet or systemd unit (`--cgroups=split`) |
| `app.slice/app-…scope`, `session.slice/…` | Desktop app or session service, not a container |

```bash
# Every container ID named in the OOM lines; if more than one prints, check each
journalctl -k --since today --no-pager -o cat | grep 'oom-kill:constraint' \
  | grep -oE 'libpod-(payload-)?[0-9a-f]{64}' | sed -E 's/libpod-(payload-)?//' | sort -u
ID=PASTE_HOG_ID   # the hog's ID from the list above

# As the container's owner (no sudo for rootless)
podman ps -a --filter id="$ID" --format '{{.ID}} {{.Names}} {{.Image}} {{.Status}}'
podman inspect "$ID" --format \
  'oomkilled={{.State.OOMKilled}} exit={{.State.ExitCode}} mem_limit={{.HostConfig.Memory}} unit={{index .Config.Labels "PODMAN_SYSTEMD_UNIT"}}'
```

- `mem_limit=0` means no cap. That's the gap to close.
- `unit=` names the quadlet's service when the container came from one. Its source file
  is under `~/.config/containers/systemd/` (rootless) or `/etc/containers/systemd/`
  (rootful); `systemctl --user cat <unit>` shows it.
- If the container was removed (`--rm`), Podman's journald events still have it:

```bash
podman events --stream=false --since 24h --filter container="$ID" \
  --format '{{.Time}} {{.Status}} {{.Name}} {{.Image}}'
```

## 5. Host state, and why systemd-oomd didn't step in

```bash
free -h
swapon --show
command -v zramctl >/dev/null && zramctl
cat /proc/pressure/memory

# systemd-oomd isn't running everywhere (Debian ships it off), so check first
if systemctl is-active --quiet systemd-oomd; then
  oomctl
  journalctl -u systemd-oomd --since today --no-pager | tail -20
else
  echo "systemd-oomd is not running on this host"
fi
```

If oomd isn't running, nothing but the kernel OOM killer was ever going to act. If it is,
it acts only on cgroups that opt in (`ManagedOOMSwap=` or
`ManagedOOMMemoryPressure=`; `oomctl` lists them), and only after swap use passes its
limit or memory pressure stays above its limit for a sustained period. A spike that
fills RAM and swap in seconds reaches the kernel OOM killer first, so "oomd did
nothing" is normal for a fast runaway. Don't rely on oomd to contain a single
container. A hard cap does that.

## 6. Fix: cap the container (needs the user's yes)

Pick the cap from what the workload legitimately needs plus headroom, not from the
size it reached while running away. `--memory-swap` equal to `--memory` means no swap
for the container, so it hits its limit quickly instead of thrashing zram.

First confirm rootless limits will be enforced (the user's systemd instance must have the
memory controller delegated; Fedora and most current systemd distros do this by default):

```bash
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers
# must include: memory
```

**Quadlet** (preferred). In the `.container` file:

```ini
[Container]
PodmanArgs=--memory=2g --memory-swap=2g

[Service]
# Optional: throttle and reclaim before the hard kill at 2g
MemoryHigh=1536M
```

```bash
UNIT=PASTE_UNIT_NAME   # e.g. tester.service, from step 4
systemctl --user daemon-reload
systemctl --user restart "$UNIT"
```

Because quadlet runs the container inside the unit's cgroup, `MemoryHigh=` under
`[Service]` covers the container too.

**Ad-hoc `podman run`** (a tester or a one-off):

```bash
podman run --memory=2g --memory-swap=2g [your usual options] IMAGE [command]
```

Optional belt-and-braces: `--oom-score-adj=1000` (or the same in `PodmanArgs=`) makes
the container the first thing the kernel kills if the host still runs out. Rootless
Podman can raise this value but not lower it.

**Verify:**

```bash
NAME=PASTE_CONTAINER_NAME
podman inspect "$NAME" --format 'mem_limit={{.HostConfig.Memory}}'
podman stats --no-stream "$NAME"
```

Next time it runs away, the journal shows `CONSTRAINT_MEMCG` and only the container's
process is killed. The desktop stays up.

## 7. Optional: keep a record for next time

`atop` logs per-process memory every interval, so the next spike can be replayed minute
by minute. Installing it is a change on the host: ask first.

Install it with the distro's own package manager (on Fedora: `sudo dnf install -y atop`).
Then find its config file from the system rather than assuming a path: the unit's
`EnvironmentFile=` first, then the package's own file list.

```bash
CONF=$(systemctl cat atop 2>/dev/null | sed -n 's/^EnvironmentFile=-\{0,1\}//p' | head -1)
[ -n "$CONF" ] || CONF=$( { rpm -qc atop 2>/dev/null || dpkg -L atop 2>/dev/null; } \
  | grep '^/etc/' | xargs -r grep -l '^LOGINTERVAL=' 2>/dev/null | head -1)
echo "atop config: ${CONF:-not found}"

if [ -n "$CONF" ]; then
  sudo sed -i 's/^LOGINTERVAL=.*/LOGINTERVAL=60/' "$CONF"
  sudo systemctl enable atop && sudo systemctl restart atop
fi

# Daily log rotation can be a separate timer that installing atop doesn't enable
# (true on Fedora). Enable it if the package ships one.
if systemctl cat atop-rotate.timer >/dev/null 2>&1; then
  sudo systemctl enable --now atop-rotate.timer
  systemctl list-timers atop-rotate.timer
fi
```

If no config file turns up, stop and tell the user rather than guessing a path.
`LOGGENERATIONS` in the same file sets how many days of logs are kept, and `LOGPATH`
where they go.

```bash
# Replay today from midnight; press m for the memory view, M to sort by memory,
# t / T to step forward / back one interval
LOGPATH=$(sed -n 's/^LOGPATH=//p' "$CONF" | tr -d '"')
atop -r "${LOGPATH:-/var/log/atop}/atop_$(date +%Y%m%d)" -b 00:00
```

## Report back

Keep it short, in this order:

1. **What happened:** global or cgroup OOM, the time window, how many processes died.
2. **The hog:** process, container name or quadlet unit, image, peak memory.
3. **The victims:** one line, for example "15 desktop processes, all under 5 MB, adj 200 to 300".
4. **Why nothing stopped it sooner:** no memory cap; oomd not configured for it or too slow.
5. **The fix:** the exact quadlet lines or `podman run` flags, waiting on the user's yes.
