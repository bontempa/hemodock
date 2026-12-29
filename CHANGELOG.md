# Changelog

## 0.3.2

- Publish Linux amd64 and arm64 container images from the tested native release binaries. The image starts in token mode without Docker Engine access by default.

## 0.3.1

- The optional updater now requests explicit digest approval for a broader range of sensitive service names. Check the matching rules in `updater/README.md` before enabling automatic updates.

## 0.3.0 (2026-12-28)

### Upgrading from 0.2

Stop submissions and let detached jobs finish. Check pending tickets, stop old writers and back up the entire private state directory before switching binaries. Keep the same state path and token file. Don't share state between running versions. See [operations](docs/operations.md) for history checks, migration and rollback.

**In passwordless LAN mode everyone on the allowed network gets whatever the start-up options allow.** Existing `--allow-actions` now covers more operations, including applying updates. Editing and shell access are both off by default. Think through who can reach the server before adding `--allow-manage` or `--allow-shell`. Both require actions. Use token mode and individual accounts if access should differ by person.

Review registry access: scheduled image checks default to every 12 hours. Automatic replacement is off by default. Keep backups of application data. Replacing a container can discard files outside mounts. Removing volumes can permanently delete data.

### Changes

- Added named accounts, stack restrictions, two-step sign-in, personal API keys and an audit log.
- Added concurrent request handling, up to four active job slots, live output, process views and container shells.
- Added Compose editing, file versions, a catalogue, command conversion and project take-down.
- Added Git polling, webhooks, deployment and rollback, plus Docker connections over SSH.
- Added image checks and updates for Compose services and standalone containers, with health checks and recovery.
- Added container creation and replacement, image builds, network controls, volume archives and selected-item clean-up.
- Added alert channels, incident tracking, delivery retries and local schedules.

See the [command reference](docs/commands.md) and [HTTP routes](docs/api.md).
