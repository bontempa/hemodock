# hemodock

[![CI](https://github.com/bontempa/hemodock/actions/workflows/ci.yml/badge.svg)](https://github.com/bontempa/hemodock/actions/workflows/ci.yml)
[![Version](https://img.shields.io/github/v/release/bontempa/hemodock)](https://github.com/bontempa/hemodock/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Inspect and manage Docker containers and Compose stacks on Linux from a web dashboard, the command line or an API. hemodock is one [Blood](https://github.com/anomalyco/blood) executable and stores action history in embedded SQLite, with no separate database service.

[Hemo Suite](https://github.com/bontempa/hemo-suite) · [Hemodock](https://github.com/bontempa/hemodock) · [Hemofiles](https://github.com/bontempa/hemofiles) · [HemoGate](https://github.com/bontempa/hemogate) · [Hemoscout](https://github.com/bontempa/hemoscout) · [Hemovane](https://github.com/bontempa/hemovane)

[Start on loopback](#quick-start) · [Try the container image](#container-image) · [Sign-in and Docker access](#sign-in-and-security)

![The stacks page: machine summary, CPU and memory, and one card per stack](docs/stacks.png)

## What you can do

- Inspect containers, follow logs, watch CPU and memory, and open a container shell.
- [Create and replace containers](docs/containers.md), build images, manage networks and back up volumes. Clean-up removes selected items. It never runs a prune.
- [Edit Compose files](docs/stacks.md), restore saved versions, start from the app catalogue or convert a `docker run` command.
- [Deploy from Git](docs/git.md) by hand, on a timer or after a webhook.
- [Check for image updates](docs/updates.md), choose when to apply them and roll back a replacement.
- [Send alerts and schedule jobs](docs/alerts-and-schedules.md) on the local server.
- [Connect to other Docker servers](docs/servers.md) over SSH without installing hemodock there.
- Give people [accounts](docs/accounts.md) and scripts [API access](docs/api.md).

Upgrading? Read the [0.3.0 upgrade notes](CHANGELOG.md) before restarting.

## Build

Use Blood 0.0.28. The native release builds use Ubuntu 24.04, Clang 18, LLD 18 and `zlib1g-dev`. Install Python 3 to prepare the browser asset. From the checkout:

```sh
blood pkg fetch
git diff --exit-code -- package.lock
bash scripts/prepare-client
blood build hemodock.main --release -o ./hemodock
./hemodock --version
```

Set `BLOOD_CPU=generic` for an older target CPU. The compiler version is pinned in [package.blood](package.blood).
The preparation step uses Python 3 and embeds the pinned browser module in the binary. Re-run it after any client source change. See [browser client development](docs/client.md).

Install Docker with its Compose plugin. Run hemodock as a user with access to the Docker socket. Git sources need Git, remote servers need OpenSSH and alert delivery needs curl.

## Releases

CI builds and tests native Linux x86_64 and arm64 app and helper archives. It tests the helper protocol and archive codec on both architectures and runs Chromium on x86_64 with a synthetic Docker Engine. On both architectures CI smoke-tests the app image without an Engine socket, and saves and reloads the helper image before checking its entry points and linkage. A matching `vX.Y.Z` tag in `bontempa/hemodock` publishes the attested app and helper archives, `SHA256SUMS` and the multi-architecture app image tagged `X.Y.Z` after both builds pass.

Download the archive for your CPU (`linux-x86_64` for `amd64`, or `linux-arm64` for `arm64`) and `SHA256SUMS` from the same release. For example, verify and extract the x86_64 app:

```sh
archive=hemodock-v0.4.4-linux-x86_64.tar.gz
awk -v file="$archive" '$2 == file' SHA256SUMS | sha256sum --check --strict &&
  tar -xzf "$archive"
```

## Local helper image

Volume browsing and [opt-in best-effort terminal cancellation](docs/terminal-cancellation.md) need the trusted `hemodock-helper:1` image installed on the **Docker daemon that will run the helper**. Choose the archive for that daemon's CPU, not the dashboard host. For example, on Linux amd64, download the helper archive and `SHA256SUMS` from the same release, then use the intended Docker context:

```sh
archive=hemodock-helper-v0.4.4-linux-x86_64.docker.tar.gz
awk -v file="$archive" '$2 == file' SHA256SUMS | sha256sum --check --strict &&
  docker image load --input "$archive" &&
  docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}}' hemodock-helper:1
```

To build the helper image locally, use the target architecture on Ubuntu 24.04, add `libarchive-dev` to the build dependencies above, then run `bash scripts/build-helpers && bash scripts/build-helper-image`. The second command explicitly builds and tags the image on the selected daemon. HemoDock never pulls, builds or installs the helper at runtime. The native helper does not install software in managed containers or require a Python interpreter at runtime. Loading it does not grant additional account or daemon permissions. See the [browse runtime notes](BROWSE_RUNTIME.md) for limits and fixtures.

## Container image

Run the image on Linux amd64 or arm64. This example publishes the dashboard on host loopback and stores the demo state in memory:

```sh
docker run --rm -d --name hemodock-demo \
  -p 127.0.0.1:9121:9121 \
  --tmpfs /state:uid=10001,gid=10001,mode=0700 \
  ghcr.io/bontempa/hemodock:0.4.4
curl --retry 8 --retry-connrefused -fsS http://127.0.0.1:9121/health
```

Open [the dashboard](http://127.0.0.1:9121) and sign in with the token from `docker exec hemodock-demo cat /state/token`. Don't put the token in command arguments, configuration files or logs. Stop the demo with `docker stop hemodock-demo` to discard its state.

The image runs as `10001:10001`. For persistent state, mount a private writable volume at `/state` owned by that identity. The default command creates `/state/token` if it doesn't exist. To supply an existing token, set `HEMODOCK_TOKEN_FILE` to its path inside the container. Use a private regular file (0600), readable by UID `10001`, with at least 32 characters.

The default command uses a disconnected Docker socket path under `/state` and doesn't enable actions, management or shell access. Keep it disconnected for demos. `HEMODOCK_SOCKET` selects a socket path inside the container; giving access to a real Docker socket grants control of its daemon. The image doesn't include Docker CLI, Compose, Git or SSH. For full host management use the native executable. Passing a command to the image bypasses the default launcher and requires the complete native argument list.

## Quick start

This example uses a new token file and the default loopback address. The first two commands list containers and stacks without changing them.

```sh
./hemodock ps
./hemodock stacks
mkdir -p "$HOME/.config/hemodock"
./hemodock new-token "$HOME/.config/hemodock/token"
./hemodock serve --token-file "$HOME/.config/hemodock/token"
```

Open http://127.0.0.1:9121 on the same machine. Enter the contents of the token file. Keep the file for the next start. `new-token` won't overwrite it.

By default the web page cannot change Docker resources. Scheduled registry checks can still run. To enable them, stop the server and add `--allow-actions` to the `serve` command. These switches don't restrict [local commands](docs/commands.md).

## Server options

Choose either a token file or passwordless LAN mode. Put global options before `serve`.

| Option | Effect |
|---|---|
| `--socket PATH` | Docker socket. Default: `/var/run/docker.sock`. |
| `--state DIR` | Private state, including history, settings and secrets. Default: `hemodock` under `XDG_STATE_HOME` or `~/.local/state`. |
| `--stacks DIR` | Root for new editor projects. Default: `stacks` under the state directory. This doesn't confine edits to that folder. |
| `--token-file PATH` | Read the administrator token at start-up. Use a private regular file (0600), at least 32 characters. |
| `--bind IP` | Listen on this numeric address. Default: `127.0.0.1`. |
| `--port N` | Listen on port 1 to 65535. Default: 9121. |
| `--allow-host NAME` | Accept another HTTP Host name. Repeat as needed. Token mode already accepts IP addresses, localhost and the machine name. |
| `--secure-cookie` | Mark the session cookie Secure. Use behind an HTTPS proxy. |
| `--passwordless-lan IFACE/PREFIX` | Direct HTTP on one private IPv4 subnet. Requires an explicit bind address. Read the [LAN restrictions](docs/operations.md) first. |
| `--allow-actions` | Allow operations such as restart, deploy, kill, image update and rollback. Required for the next two switches. |
| `--allow-manage` | Also allow management, including editing, creation, deletion and administrator settings. |
| `--allow-shell` | Also allow commands inside containers. Independent of management. |
| `--icons DIR` | Load your own SVG, PNG or WebP icons up to 128 KiB. Match the file stem to a container, service, image or stack name. |

## Sign-in and security

In token mode, sign in with the start-up token or a named account and password. Accounts can require an authenticator code. Scripts can send the token or a personal API key as a bearer credential. The token stays an administrator credential even after you add accounts.

**Passwordless LAN mode gives every eligible device administrator access within the start-up switches.** There's no account check. Don't use it on a shared network. Editing and shell access are both off by default.

- Treat Docker access as root access. Even a deploy can run code from changed files. Only trust projects, images and repositories you control or have reviewed.
- There is no built-in TLS. Keep the listener on loopback or use an [HTTPS reverse proxy](docs/operations.md) in token mode. Don't expose the dashboard to the internet.
- Logs, commands, configuration files, output and backups can contain secrets. Protect the state directory and its backups. Check permissions before sharing a screen or exporting data.
- Back up application data before replacing containers or deleting volumes. A rollback isn't a data restore.

## Limits

The server accepts up to 128 clients and can have 12 requests waiting on Docker workers. It admits up to four active jobs at once. Schedules in a wait step don't count toward that limit. Jobs on related resources can still interfere. Wait for one change to finish before starting another on the same application.

Remote controls don't include Compose deployment or a shell. Local graphs use Linux cgroup v2. Compose output from a normal stack deploy arrives after each step. See [operations](docs/operations.md) for systemd, pending jobs, migration, app checks and Prometheus.

### Terminal disconnect and cleanup

Disconnect closes the terminal connection; it does not confirm that container processes stopped. Best-effort cancellation uses the local native helper only for opted-in disposable containers with a private PID namespace. See [terminal cancellation](docs/terminal-cancellation.md) for requirements and limits.

HemoDock does not fall back to signaling a numeric PID or stopping the container to clean up a terminal.

## Tests

From the checkout after building:

```sh
blood test
node tests/telemetry.cjs
python3 tests/integrations.py ./hemodock
python3 tests/lan.py ./hemodock
python3 tests/hostile.py ./hemodock
bash scripts/build-helpers
python3 -B tests/browse_helper.py out/hd-browse
python3 -B tests/browse_codec.py out/hd-browse
python3 -B tests/browse_bridge.py ./hemodock out/hd-browse
python3 -B tests/terminal_cleanup.py ./hemodock
```

The Python checks above use fixtures. The LAN test needs Linux and a C compiler. For browser checks, install Playwright for Node and set `HEMODOCK_TEST_BROWSER` to Chromium's executable path.

`python3 tests/e2e.py ./hemodock` uses **real Docker**. Run it only on a disposable test host. It creates and removes a project.

## Credits

The idea comes from [Komodo](https://github.com/moghtech/komodo). hemodock is an independent program. It shares no code with Komodo and isn't affiliated with it.

## Licence

MIT
