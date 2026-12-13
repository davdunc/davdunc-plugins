# linux-ops

Host operations for Fedora-first Linux machines that run workloads in Podman. Skills check the OS first and discover distro paths from the system, so they also work on CentOS Stream, AlmaLinux, RHEL, Debian and Ubuntu. Linux only.

## Skills

| Skill | Use when |
|-------|----------|
| **oom-triage** | The desktop crashed or logged you out, apps vanished, or the journal shows `Out of memory: Killed process`. Separates the victims from the real hog, maps the hog to its Podman container or quadlet, explains why systemd-oomd didn't act, and gives the exact cap (`PodmanArgs=--memory=… --memory-swap=…`) so the next spike dies inside the container. |

## Installation

```bash
claude plugin install davdunc/davdunc-plugins --path linux-ops

# Or copy the skill directly
cp -r linux-ops/skills/oom-triage ~/.claude/skills/
```

## Expectations

- `journalctl`, `podman`, and `systemctl` on the host. Rootless containers are inspected as their owning user, not with `sudo`.
- Diagnosis steps only read. Changes (container limits, quadlet edits, installing `atop`) are shown first and applied only after you say yes.

## License

MIT
