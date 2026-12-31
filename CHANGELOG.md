# Changelog

## 0.4.4

History tables, restricted views and alerts reuse validated events without converting them to JSON and back. Each request still checks the current database.

## 0.4.3

- Read only the active inventory view when navigating: containers and stacks keep coming from the overview, stack-limited accounts read history only, and stale replies from a previous session or view are discarded. Badges show only data loaded in the session, and unchanged app-health notes reuse their projection.
- Pass terminal and log stream chunks to the browser client as base64 strings; the client keeps accepting the previous decimal byte arrays. Shared browser search batches rows per WebAssembly call.
- Collect remote server container stats with up to four concurrent requests while preserving container order and dropping failed readings. Non-collector commands remain single-threaded.

## 0.4.2

- Include the sign-out visibility fix from the unreleased 0.4.1 tag: show **Sign out** for signed passkey sessions when the Docker overview is unavailable.
- Update strict Chromium fixtures to answer the expected signed-out `GET /passkey/status` read.

## 0.4.1 (unreleased)

Tagged but not released; superseded by 0.4.2.

- Show **Sign out** for signed passkey sessions when the Docker overview is unavailable, so the standalone page does not hide session sign-out.

## 0.4.0

- Build with Blood 0.0.28 and embed the browser WebAssembly client in the native binary. Source builds require zlib development files.
- Optional [standalone passkeys](docs/passkeys.md) use the system `openssl` command. Enrollment still requires the token or an admitted LAN session, and Docker editing remains opt-in.
- Review Docker image import conflicts and recorded file, Compose and registry changes before applying them. The standalone updater can report receipt and hold status without contacting Docker.
- Install the [native helper image](README.md#local-helper-image) on the selected daemon for volume browsing and opt-in terminal cancellation. The helper is packaged separately for Linux amd64 and arm64, uses no Python at runtime, and is never provisioned by the app. Source builds of the helpers require libarchive development files.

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
