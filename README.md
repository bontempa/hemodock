# hemodock

A small manager for Docker containers and Compose stacks on one Linux machine, written in [Blood](https://github.com/anomalyco/blood). It is a single program of about 1 MB with a command line and a web page. There is no database and no agent.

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

IP addresses, `localhost` and the machine's own name are always accepted.

The page works on a phone as well as on a desktop. Open a container to see its graphs, follow and search its logs, copy or download them, and read its settings. Published TCP ports become links to the app, except well-known database, mail and discovery ports. Press `/` to search and Esc to close.

**Icons.** Put SVG, PNG or WebP files in a folder and pass it with `--icons`. A file is used for the container, Compose service, image or stack that has the same name, so `library.svg` covers a stack called `library`. Files over 128 KiB are skipped. Without an icon, the page shows the first letter. hemodock ships no app icons.

**Usage.** The server reads CPU and memory from Linux control groups (version 2) every 5 seconds, and keeps the last 120 readings in memory. It does not ask Docker for them. Container CPU is a share of one core, so it can pass 100%. Memory leaves out inactive file cache, like `docker stats`. Anything that cannot be read shows a dash.

To run it as a systemd user service, start from `contrib/hemodock.service`. Keep its `KillMode=process` line: without it, restarting the service also kills a deployment in progress.

## Deploying

hemodock does not store your Compose files. It reads the labels Compose puts on containers to find the project directory, Compose files and environment files, and uses those files as they are on disk now. So it only knows stacks that still have at least one container.

It refuses to deploy, and says why, when a file is missing or cannot be read, or when the containers of a stack were started with different files. Services that were stopped, or are new in the file, are started by a deploy. If the pull fails, nothing is changed.

One web action runs at a time. Stopping the server does not interrupt it: the action finishes on its own and is written to the history.

## API

Send `Authorization: Bearer TOKEN`. Requests that change something also need `Content-Type: application/json` and `X-Hemodock: 1`.

| Path | Answer |
|---|---|
| `GET /health`, `GET /version` | open to anyone who can connect |
| `GET /api/overview` | containers, stacks, usage and the current action |
| `GET /api/icons` | icons from `--icons`, as data URIs |
| `GET /api/containers/NAME`, `.../logs?tail=N` | details and logs |
| `GET /api/images`, `volumes`, `networks`, `history`, `job` | lists, and the current or last action |
| `POST /api/containers/NAME/ACTION`, `POST /api/stacks/NAME/ACTION` | start an action; follow it at `/api/job` |

## Security

- Access to Docker's socket is equivalent to root. Anyone with the token and `--allow-actions` can start whatever your Compose files describe.
- The server has no encryption of its own. Keep it on loopback, or put an HTTPS proxy or a private network in front.
- Values of environment variables are never shown, only their names. Logs, container commands and messages from Compose are shown as they are, and can contain secrets.
- There is one token and no separate users. Sessions last 12 hours and end when the server stops.

## Tests

```sh
blood test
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
| `usage.blood`, `icons.blood` | CPU and memory readings, and app icons |
| `page.blood`, `style.blood`, `script.blood` | the web page |
| `native/append.c` | adds one whole line to the history file |

The server never acts itself. It starts its own binary with the matching command, so the web page and the terminal share the same code.

## Limits

Linux and local Docker only; tested only on x86-64 with Docker 29. There are no multiple servers, image builds, Git repositories, schedules, alerts, file editing or user accounts. The server handles one request at a time, so a slow answer from Docker holds up the others for up to 5 seconds per question. Compose output appears when each step ends, not line by line. Blood is pre-alpha, so a newer compiler may need changes here.

## Credits

The idea comes from [Komodo](https://github.com/moghtech/komodo), a far more complete system for building and deploying across many servers. hemodock is an independent program that shares no code with it and is not affiliated with it.

## Licence

MIT
