# hemodock

A small manager for Docker containers and Compose stacks on one Linux machine, written in [Blood](https://github.com/anomalyco/blood). It is a single program with a command line, a web page and an embedded SQLite action database. There is no separate database service or agent.

![The stacks page: machine summary, CPU and memory, and one card per stack](docs/stacks.png)

```text
$ hemodock stacks
NAME     STATE    RUNNING  TOTAL  DIRECTORY          DEPLOY_BLOCKED
library  running  3        3      /srv/apps/library  -
photos   partial  1        2      /srv/apps/photos   missing or unreadable file: /srv/apps/photos/compose.yaml
```

(Example values.)

- See containers, stacks, images, volumes, networks and logs.
- Watch CPU and memory for each container, with the last 10 minutes as a graph.
- Start, stop and restart containers and stacks.
- Deploy a stack: pull its images, then run `docker compose up` with the files it was started from.
- Keep a history of every action, from the terminal or the web.

hemodock never prunes, and never deletes images or volumes. A deploy can replace containers, as Compose normally does.

## Build

You need Blood 0.0.23, Clang 16 or newer, and LLD. To run it you need Docker with the Compose plugin, and permission to use Docker's socket.

```sh
blood pkg fetch
blood test
blood build hemodock.main --release -o ./hemodock
./hemodock ps
```

Set `BLOOD_CPU=generic` when building for an older processor than your own.

## Command line

| Command | Effect |
|---|---|
| `ps`, `stacks`, `images`, `volumes`, `networks`, `history` | print a table, or JSON with `--json` |
| `logs CONTAINER [--tail N]` | print the last N lines, 1 to 5000 (default 200) |
| `start`, `stop`, `restart` `CONTAINER` | act on one container |
| `stack start`, `stop`, `restart`, `deploy` `STACK` | act on a Compose stack |
| `new-token PATH` | write a random access token to a new private file |
| `serve --token-file PATH` | run the web page and API |

`--socket PATH` picks another Docker socket. `--state DIR` picks where the history is kept (default `~/.local/state/hemodock`). Names must match exactly. The exit code is 0 for success, 1 for failure and 2 for a wrong command line.

## Web page

```sh
hemodock new-token ~/.config/hemodock-token
hemodock serve --token-file ~/.config/hemodock-token
```

Then open http://127.0.0.1:9121 and sign in with the token in that file.

| Option | Meaning |
|---|---|
| `--allow-actions` | allow start, stop, restart and deploy; without it the page is read-only |
| `--bind IP`, `--port N` | where to listen (default `127.0.0.1` and 9121) |
| `--icons DIR` | show your own app icons; see below |
| `--allow-host NAME` | accept this name in the address bar; may be repeated |
| `--secure-cookie` | use when the page is reached over HTTPS |

In token mode, IP addresses, `localhost` and the machine's own name are always accepted.

**Optional passwordless LAN mode (Linux, direct HTTP only).** Use only on an
isolated network where you trust every device. Replace the token option, not
just the bind address:

```sh
hemodock serve --bind "$LAN_IPV4" --passwordless-lan "$INTERFACE/$PREFIX" --port 9121
```

Use the exact RFC 1918 address and numeric prefix length (16–30) assigned to
an active broadcast interface. The server checks the address and mask, pins
the socket to that device with `SO_BINDTODEVICE`, and checks each accepted
socket's device, local address and actual IPv4 peer before reading HTTP. Only
other hosts on that subnet qualify for the application. Changes to the
address or mask require reconfiguration. No wildcard, proxy,
`--allow-host`, `--secure-cookie`, login, logout or token fallback. Do not
forward this port or put it behind NAT or a proxy: a relay on the subnet can
make outside traffic look local. Use the numeric IP and port in the browser.

Every eligible device can read logs and inventory without signing in. Adding
`--allow-actions` also grants every such device Docker controls, including
Compose deploy, with root-equivalent risk. The access mode alone never enables
actions. POSTs require the exact `Origin: http://IP:PORT` (omit port 80),
JSON and `X-Hemodock: 1`. These checks protect browsers, not against a
malicious LAN device. For local monitors this mode also requires a separate
listener on `127.0.0.1` at the same port. Only requests from `127.0.0.1`
with the matching numeric Host can get `ok` from `GET /` and `GET /health`.
No dashboard, API, POST or other route is available there. If either bind
fails, the server exits. Local health does not test LAN reachability.

The page works on a phone as well as on a desktop. Open a container to see its graphs, follow and search its logs, copy or download them, and read its settings. Published TCP ports become links to the app, except well-known database, mail and discovery ports. Press `/` to search and Esc to close.

**Icons.** Put SVG, PNG or WebP files in a folder and pass it with `--icons`. A file is used for the container, Compose service, image or stack that has the same name, so `library.svg` covers a stack called `library`. Files over 128 KiB are skipped. Without an icon, the page shows the first letter. hemodock ships no app icons.

**Usage.** The server reads CPU and memory from Linux control groups (version 2) every 5 seconds, and keeps the last 120 readings in memory. It does not ask Docker for them. Container CPU is a share of one core, so it can pass 100%. Memory leaves out inactive file cache, like `docker stats`. Anything that cannot be read shows a dash.

To run it as a systemd user service, start from `contrib/hemodock.service`. Keep its `KillMode=process` line: without it, restarting the service also kills a deployment in progress.

## Read-only observations

**App checks (optional).** Set `HEMODOCK_HEALTH_URL` on the server to a trusted
Homepage backend, in the form `http://127.0.0.1:9000/api/app-health` (example;
use a numeric IPv4 address and explicit port). Leave it unset to disable this.
No new listener, browser request or background timer is needed. Authenticated
`GET /api/overview` requests share a 15-second cache, including errors. A cache
miss can hold up the server for up to 250 ms of network time. No redirects,
credentials or cookies; HTTP only, so keep this on a trusted network.

The backend must return a small JSON object (8 KiB including HTTP headers):

```json
{"at":1700000060,"apps":{"plex":{"ok":false,"since":1700000000,"last_ok":1699999970}}}
```

Times are Unix seconds. Only `plex`, `jellyfin`, `sonarr`, `radarr`, `prowlarr`
and `nzbget` match, by exact container name. The overview's `app_health` has
`state`, `at` and an `apps` list with `name`, `ok`, `since`, `last_ok` and
`failure_seconds` (at the time of the check, not a running estimate). Unknown
values stay null. The page distinguishes missing apps, unknown results, stale
checks (over 90 seconds old), invalid data including future times, and connection
or HTTP errors. Only fresh failures count toward Needs attention. No app result
changes Docker health, enables an action or triggers a restart.

**History** merges the existing action journal with `observations` from the
same overview. It shows deployments and restarts alongside observed container
replacements, starts, exits, restarts, unhealthy transitions and app failures
or recoveries. Docker times are when seen, not the exact time of the event.
The first known app status sets a baseline. Only changes between known `ok`
values create events, dated by `since` when known. Gaps and collector timestamp
resets do not themselves create events. A nonzero exit does not identify its
cause. The last 100 observations are in memory only, across at most 2,048
tracked container names at a time. Observations depend on overview requests:
brief restarts between reads or changes while the page is closed can be missed.
The `/api/history` response format is unchanged. `history`
and `GET /api/history` show the newest 200 valid actions. Try `hemodock history
--search deploy --json` or type in History to search **before** that limit.
Search matches a literal case-insensitive substring of the target, action,
kind, source, result (`ok`, `done`, `failed`), Unix timestamp or duration.

### History migration and rollback (Linux)

Stop **all** older servers, detached jobs and CLI writers first. Don't mix
versions on one state directory. Use a trusted local path without symlinks,
owned by the service user (directory 0700, files 0600, one link). Back it up,
then run `hemodock --state DIR history-export` as that user with output
redirected to a **new private file outside DIR**, not to `history.jsonl`.
Any first history operation can perform this same migration. No Docker calls
are needed. On Linux the file checks require `openat2` support.

Blood's `bsqlite` imports valid UTF-8 JSONL events in file order, duplicates
included, in one transaction. As in the old view, malformed records are not
actions. The `hemodock_v2` row stores original byte length, Base64 SHA-256,
imported and rejected nonempty line counts, total and pending counts. Check
those against the backup and compare the full export before enabling writes.
Invalid UTF-8 or a source larger than 64 MiB stops migration. The importer
closes, reopens and compares the rows before atomic rename. It never writes
`history.jsonl` or the obsolete `history.db` projection. After publication
only `actions.db` is authoritative. Legacy edits are ignored, not merged.

Keep `actions.sealed`, `actions.db` and any `actions.db-*` together. An
unexpected `actions.import*`, missing member, unsafe path, failed validation
or lock timeout is an error, never a reason to scan or append JSONL. After
an interrupted **initial** migration stop writers, save the entire directory,
and only if you verified no actions were accepted yet, restore the original
pre-migration backup to a fresh directory and repeat. Otherwise restore a
verified complete DB backup. Never delete a seal or journal to clear an error.

Actions reserve a ticket before Docker. History shows completed events only.
`history-pending` lists outstanding tickets and whether a worker claimed them.
A pending web job blocks another web job even after a server restart. A
failed final commit can mean Docker already succeeded. **Do not rerun it.**
Stop submissions, check the history and pending list again, wait for detached
workers and inspect Docker independently. Only for a known outcome run
`history-resolve TICKET ok` or `history-resolve TICKET failed` locally.
This records the result once (elapsed time includes recovery), never executes
an action and refuses while a worker holds a lease. Leave unknowns pending.

For rollback after new actions, quiesce every writer and resolve pending
work first. Export all completed rows oldest first to a **fresh** directory:

```sh
umask 077
mkdir -m 700 "$NEW" &&
  hemodock --state "$DIR" history-export > "$NEW/history.jsonl" &&
  hemodock --state "$DIR" history-export > "$NEW/verify" &&
  cmp "$NEW/history.jsonl" "$NEW/verify" &&
  hemodock --state "$DIR" history --json > "$NEW/current" &&
  "$OLD_BINARY" --state "$NEW" history --json > "$NEW/legacy" &&
  cmp "$NEW/current" "$NEW/legacy"
```

Check every exit status. Switch the old version to NEW only after comparison;
retain DIR unchanged. Returning to the new version after legacy writes requires
migrating NEW, **not** reopening the stale database in DIR.

The Stacks, Containers and Images filters combine immediate local matches with
Blood fuzzy results (e.g. `lghhs` for `lighthouse`). Container sorting still
follows the selected column. A failed remote search leaves local filtering
available; in History this is limited to the visible window.

For Prometheus, scrape `/api/metrics` on the administrative listener with the
same access rules as the overview. It reports the container count, running
and unhealthy gauges, CPU in cores, working set and finite limit in bytes.
The only label is `container`. Missing readings are omitted, not zero, and
disappeared containers drop out on the next scrape. No metrics or search
endpoint is exposed on the LAN mode's loopback health listener.

For a same-name replacement seen within two minutes, History compares the last
available CPU and RAM reading before it with the first available reading after
it (up to two minutes on either side, waiting for a CPU interval). Missing
readings stay unavailable. An image ID change is labeled **Image update**;
a replacement alone does not prove a deployment or a performance change.

**Compose drift** on a stack is advisory: conflicting project labels, differing
config hashes between replicas of one service, or a Compose or environment file
newer than a member container. Only metadata is checked; no file contents are
loaded or Compose commands run for this check. A touch can produce a warning;
unchanged timestamps cannot prove the effective configuration matches. Unknown
metadata is not a clean bill of health. Only the existing deployment checks can
block deployment.

## Deploying

hemodock does not store your Compose files. It reads the labels Compose puts on containers to find the project directory, Compose files and environment files, and uses those files as they are on disk now. So it only knows stacks that still have at least one container.

It refuses to deploy, and says why, when a file is missing or cannot be read, or when the containers of a stack were started with different files. Services that were stopped, or are new in the file, are started by a deploy. If the pull fails, nothing is changed.

One web action runs at a time. Stopping the server does not interrupt it: the action finishes on its own and is written to the history.

## API

In token mode send `Authorization: Bearer TOKEN`. Requests that change something also need `Content-Type: application/json` and `X-Hemodock: 1`.

| Path | Answer |
|---|---|
| `GET /health`, `GET /version` | open to anyone who can connect |
| `GET /api/overview` | containers, stacks with drift hints, usage, app health, observations and the current action |
| `GET /api/icons` | icons from `--icons`, as data URIs |
| `GET /api/containers/NAME`, `.../logs?tail=N` | details and logs |
| `GET /api/images`, `volumes`, `networks`, `history`, `job` | lists, and the current or last action |
| `GET /api/metrics` | Prometheus text 0.0.4, current inventory and cgroup samples |
| `POST /api/search` | JSON `{"scope":"stacks","query":"lghhs"}`; 1–128 bytes, up to 200 names (`stacks`, `containers`), IDs (`images`) or newest matching action records (`history`) |
| `POST /api/containers/NAME/ACTION`, `POST /api/stacks/NAME/ACTION` | start an action; follow it at `/api/job` |

## Security

- Access to Docker's socket is equivalent to root. Anyone with the token and `--allow-actions` can start whatever your Compose files describe.
- The server has no encryption of its own. Keep it on loopback, or put an HTTPS proxy or a private network in front.
- Values of environment variables are never shown, only their names. Logs, container commands and messages from Compose are shown as they are, and can contain secrets.
- There is one token and no separate users. Sessions last 12 hours and end when the server stops.

## Tests

```sh
blood test
node tests/telemetry.cjs              # offline UI fixtures, no Docker or HTTP
python3 tests/integrations.py ./hemodock  # fake Engine, SQLite, concurrent CLI and API
# Optional UI check: install Playwright for Node and set HEMODOCK_TEST_BROWSER to Chromium's executable path for integrations.py.
python3 tests/lan.py ./hemodock       # Linux + cc, loopback LAN fixtures and fake Engine
python3 tests/hostile.py ./hemodock   # fake Docker socket, malformed and hostile requests
python3 tests/e2e.py ./hemodock       # real Docker, on a temporary project it creates and removes
```

## How it works

| File | Role |
|---|---|
| `engine.blood` | HTTP over Docker's socket |
| `model.blood`, `resources.blood`, `logs.blood` | turn Docker's replies into containers, stacks, lists and log lines |
| `actions.blood`, `history.blood` | run one action and record it |
| `view.blood` | tables and JSON |
| `http.blood`, `auth.blood`, `routes.blood` | request rules, sessions and API |
| `serve.blood`, `clients.blood`, `jobs.blood` | poll loop, connections and the running action |
| `health.blood`, `telemetry.blood` | optional app checks, observations and drift hints |
| `usage.blood`, `icons.blood` | CPU and memory readings, and app icons |
| `page.blood`, `style.blood`, `script.blood` | the web page |
| `monitor.blood`, `search.blood` | Prometheus exposition and fuzzy inventory search |
| `hemocore/` | shared Blood snapshot, including bounded argument and HTTP length parsing |
| `native/append.c` | history file admission, migration publish and operation leases |

The server never acts itself. It starts its own binary with the matching command, so the web page and the terminal share the same code.

## Limits

Linux and local Docker only; tested only on x86-64 with Docker 29. There are no multiple servers, image builds, Git repositories, schedules, alerts, file editing or user accounts. The server handles one request at a time, so a slow answer from Docker holds up the others for up to 5 seconds per question. Compose output appears when each step ends, not line by line. Blood is pre-alpha, so a newer compiler may need changes here.

## Credits

The idea comes from [Komodo](https://github.com/moghtech/komodo), a far more complete system for building and deploying across many servers. hemodock is an independent program that shares no code with it and is not affiliated with it.

## Licence

MIT
