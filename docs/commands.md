# Command reference

Run `hemodock [options] COMMAND`. Replace uppercase arguments with your values. Use exact names. Put global options before the command, especially before groups like `file` and `server`. Local commands use your OS permissions, not web roles.

| Option | Meaning |
|---|---|
| `--state DIR` | Use the server's private state directory to share settings and history. |
| `--socket PATH` | Select a local Docker socket. |
| `--stacks DIR` | Choose the same managed project root as the server. |
| `--server NAME` | Use [SSH](servers.md) for inventory lists, logs and container or stack start, stop and restart only. |

## Inspect and operate

| Command | Effect |
|---|---|
| `--help`, `--version` | Print built-in usage or version. |
| `ps`, `stacks`, `images`, `volumes`, `networks` | List resources. Append `--json` for JSON. |
| `logs NAME [--tail N]` | Last 1 to 5000 lines, default 200. |
| `follow NAME... [--tail N]` | Follow up to 64 containers. Use 0 to 5000 prior lines, default 200. |
| `exec NAME [--user USER] [--] [COMMAND...]` | Run a command or open a shell (bash if available, otherwise sh). |
| `start NAME`, `stop NAME`, `restart NAME` | Change one container. |
| `stack start STACK`, `stack stop STACK`, `stack restart STACK` | Operate on the project. |
| `stack deploy STACK` | Pull and bring up the project using current files. |
| `history [--search TEXT] [--json]` | Newest 200 matching actions. Search accepts up to 128 bytes. |
| `history-export` | Write completed actions as JSON Lines, oldest first. Refuses pending work. |
| `history-pending` | List outstanding tickets and claims. |
| `history-resolve TICKET RESULT` | Record `ok` or `failed` for a known outcome. Read [recovery](operations.md) first. |
| `new-token PATH` | Create a private token file. |
| `serve --token-file PATH`, `serve --passwordless-lan IFACE/PREFIX --bind IP` | Start the web server. See [all options](../README.md). |

## Containers and storage

| Command | Effect |
|---|---|
| `container create NAME` | Read supported Docker create settings as JSON from standard input and start the container. |
| `container recreate NAME [EXPECTED_ID] [--start] [--keep-defaults]` | Read changes as JSON. Optionally start a stopped replacement or accept merged defaults if the old image is missing. |
| `container recreate NAME --image REF [EXPECTED_ID]` | Replace using another image, without reading input. `container recreate --help` shows both forms. |
| `container recover NAME` | Finish or undo an interrupted replacement. |
| `container start NAME...`, `container stop NAME...`, `container restart NAME...` | Act on one or more names in order. |
| `container pause NAME`, `container unpause NAME` | Suspend or resume processes. |
| `container kill NAME [SIGNAL]`, `container rename NAME NEW_NAME` | Send a signal or change a name. |
| `container rm NAME... [--force] [--volumes]` | Remove containers. Force allows running ones. Volumes here means anonymous volumes. |
| `image pull REF`, `image build REF` | Pull from a registry or build from a Dockerfile on standard input. |
| `image history REF`, `image tag REF TAG`, `image rm REF` | Read layers, add a tag or remove an image or tag. |
| `volume create NAME [--config]`, `network create NAME [--config]` | Use defaults or read JSON from standard input with `--config`. |
| `volume backup NAME`, `volume backups`, `volume restore NAME ARCHIVE` | Create, list or restore a [volume archive](containers.md). |
| `volume rm NAME`, `network rm NAME` | Remove an unused resource. Volume deletion is permanent and has no CLI prompt. |
| `network connect NAME CONTAINER`, `network disconnect NAME CONTAINER` | Attach or detach a container. |
| `system df`, `system clean ID... [--confirm=delete]` | Inspect disk use or remove selected IDs from that report. Volume IDs require confirmation. |

## Files, apps and Git

| Command | Effect |
|---|---|
| `file list STACK`, `file show STACK FILE` | List editable files or print one, including secrets. |
| `file check STACK` | Validate the current project. |
| `file check-new STACK`, `file create STACK`, `file create-deploy STACK` | Read Compose text from standard input. Validate only, save, or save and start. Create alone can start with an empty services map. |
| `file save STACK FILE`, `file deploy STACK FILE` | Validate and save text from standard input. Deploy also runs Compose up. |
| `file versions STACK FILE`, `file restore STACK FILE VERSION` | List saved versions or restore one without deploying. |
| `file down STACK [--volumes] [--confirm-invalid]` | Take down the project. Read the [deletion warnings](stacks.md) first. |
| `file delete STACK` | Remove a managed project folder after take-down. |
| `template list`, `template show NAME`, `template save` | List apps, print Compose text or save a JSON array from standard input. |
| `git`, `git --help`, `git list [--json]` | Show Git help or list sources as JSON. |
| `git add NAME`, `git edit NAME` | Read [source JSON](git.md) from standard input or append `URL [BRANCH [FOLDER [FILE]]]`. |
| `git check NAME`, `git diff NAME` | Fetch changes or print the saved preview. |
| `git deploy NAME [FULL_COMMIT]`, `git rollback NAME [FULL_COMMIT]` | Deploy or restore a revision. Append `--confirm-replace` only for a deliberate takeover. |
| `git remove NAME` | Forget the source, not its checkout or containers. |

## Updates and automation

| Command | Effect |
|---|---|
| `update check [--json] [--only NAME...]` | Check running containers. A partial check replaces the saved list. |
| `update policy NAME MODE` | Set `off`, `notify` or `auto` with default timing. |
| `update apply NAME` | Apply eligible updates for a stack or standalone container. |
| `update rollback [NAME]` | Roll back the latest eligible update, optionally by stack or container. |
| `update resolve` | Inspect and settle an [interrupted update](updates.md). Recover any interrupted container edit first. |
| `alert list`, `alert test CHANNEL` | Show alert settings and incidents or send a test. |
| `alert mute MINUTES`, `alert unmute` | Pause delivery for 1 to 525600 minutes or resume it. |
| `schedule list`, `schedule next NAME` | List plans or preview times. A quoted cron expression also works instead of NAME. |
| `schedule add [JSON]`, `schedule edit [JSON]` | Supply a [plan](alerts-and-schedules.md) as one argument or on standard input. |
| `schedule run NAME`, `schedule remove NAME` | Run now or remove the plan. |

## Accounts and servers

| Command | Effect |
|---|---|
| `user list`, `user add NAME ROLE [STACK...]` | List accounts or create one. Pipe the password on standard input. |
| `user role NAME ROLE [STACK...]` | Replace role and scope. No stack names means unrestricted scope. |
| `user password NAME`, `user reset-two-step NAME` | Read a new password from standard input or clear two-step sign-in. |
| `user disable NAME`, `user enable NAME`, `user remove NAME` | Block, unblock or delete an account. |
| `server list [--json]`, `server test NAME`, `server remove NAME` | List connections, test Docker through SSH or forget a server. |
| `server scan NAME USER HOST`, `server add NAME USER HOST`, `server edit NAME USER HOST` | Read the fingerprint, register a server or replace its settings. Append `--port N`, `--key PATH`, `--socket PATH`, `--off` or `--fingerprint SHA256:HASH` as needed. |

Exit codes: 0 for success, 1 for a reported failure and 2 for usage errors. `exec` can return the program's own exit code.
