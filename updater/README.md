# Hemodock Update

A standalone Linux/Blood, one-shot alternative to Watchtower for explicitly
approved Compose services. No server or interpreter in production. Requires
Docker CLI with Compose v2, the local Unix socket and trusted manifests.
The only C code handles directory locking, path checks, mount identity and durable receipts.

## Build and prove offline

From `updater/` with Blood 0.0.28:

```sh
blood check && blood lint && blood test
blood build --release -o hemodock-update
python3 tests/fixture.py ./hemodock-update
python3 tests/status.py ./hemodock-update
d=$(mktemp -d)
cc -Wall -Wextra -Werror journal.c tests/mount.c -Wl,--wrap=stat,--wrap=statx,--wrap=realpath,--wrap=open,--wrap=close,--wrap=fstat,--wrap=fstatfs,--wrap=ioctl -o "$d/hdu-mount-test"
"$d/hdu-mount-test"
cc -Wall -Wextra -Werror journal.c tests/journal.c -Wl,--wrap=fsync -o "$d/hdu-journal-test"
"$d/hdu-journal-test" "$d"
```

The default black-box suite supplies an absolute synthetic engine executable and two
fictional Compose files. It does not require Docker or contact registries.

`tests/compose_local.py` is a separate opt-in integration test for an authorized
local Docker host only. It requires Compose 5.8.1 and existing distinct Alpine
3.20 and latest images. It refuses an occupied `hdu-check-zwlmjrm9` namespace,
uses private tags, isolated 64 MiB containers, no ports, no networks or mounted
volumes and a shim to simulate registry pulls. The bad bind case renders a
config only; the shim refuses mutations for negative preflights. Do not run
this test on an unapproved host.

## Interface

```text
hemodock-update --dry-run|--apply ALLOW.json /absolute/private/state /absolute/path/to/docker
hemodock-update status --json /absolute/private/state
```

All four arguments are required for dry run and apply. Use one existing
owner-only state directory (mode 0700) for every invocation. The engine path is
trusted executable code.
Dry run reads the local engine and rendered configuration, records eligibility,
and **does not pull or predict remote changes**. Apply pulls and can replace
containers. Exit 0 means completed (including excluded, held and unchanged);
1 means failure, including a successful rollback; 2 means usage/lock error.
First error stops the session. Successful earlier services remain updated.

`status --json` reads receipts only. Pass the absolute state directory without
a trailing slash. It does not read the allowlist, call Docker,
create a receipt or remove a hold. The JSON has a `pending` boolean (whether a
hold exists) and a `receipts` array, sorted by filename. Each entry contains a
`name` and `status`: `pending` if the hold links to that receipt, `completed`
if the journal has a valid final completion record, or `incomplete` otherwise.
A legacy hold can set `pending` without identifying a receipt. A busy or unsafe
state directory, or an unreadable receipt, exits 2 without partial JSON. Exit 0
means the report was read, not that a service is healthy or safe to replay.

Copy `allow.example.json` as a starting point only. Its dashboard, media and
protected targets are fictional, not host inventory. Authorize only audited
projects, in desired order, using exact `project`, `service`, absolute
`directory`, ordered absolute `files` (including overrides) and explicit
`image` with tag. The list is the entire scope: no wildcard, implicit stack,
creation of missing services or broad prune. Keep this file, parent directories,
manifests and environment inputs trusted. Configure each service independently:

- `approve`: empty for tracking the configured tag; `hold` for no pull;
  `sha256:` + 64 lowercase hex digits to pull only that repository digest.
  Case-insensitive `postgres`, `vehicle` or `fin`
  substring matches anywhere in a project name, service name or image reference
  require an approved digest. The broad `fin` match can also catch unrelated
  names. Explicitly gate sensitive aliases that do not match. Promote a digest
  only after backup, migration review and separate application-specific tests.
  Image rollback **does not** restore databases, files, remote state or side effects.
- `require_health`: true requires an existing healthy Docker health check;
  false permits a running-state stability check when no health check exists.
- `required_mounts`: optional list of exact mounted paths and filesystem UUIDs,
  e.g. `[{"target":"/mnt/media","uuid":"11111111-2222-3333-4444-555555555555"}]`.
  Use canonical absolute paths (no symlinks or trailing slash). A read-only
  directory descriptor pins the root during inspection. Linux `statx` must
  confirm a mount root and matching mount ID and inode on recheck. For Btrfs,
  provide the lowercase filesystem UUID from `findmnt`, not a subvolume or
  metadata UUID. `BTRFS_IOC_FS_INFO` must return that exact FSID. Other
  filesystems require the block device from `/dev/disk/by-uuid` to match the
  mounted device number. Inaccessible or unsupported identities fail closed.
- `cleanup`: defaults true. After a verified replacement, remove only its
  untagged previous image by full ID, without force or parent pruning, and
  only if no running or stopped container still references it.

For each allowlist entry, discovery filters all containers by both Compose
labels, then verifies the unique container, project, service, ordered files,
working directory, image and Compose config hash. Multiple replicas, one-offs,
custom environment-file labels, drift, unsupported mounts and unhealthy or
restarting containers are refused. The project directory supplies `.env`.
Watchtower enable=false, monitor-only, no-pull and `hemodock.update=false`
labels exclude services; so do local builds, `pull_policy: never`, `local/`,
Watchtower and Hemodock. Bind sources must exist as files or directories and
match the rendered model. Named volumes must match existing mounts. Host path
existence does not prove the expected disk is mounted or app UID access.

Apply checks every target before the first pull, then repeats per-target checks.
Apply compares the pulled repository digest's local image ID with the tag and
running image. It rechecks identity and mounts before single-service Compose
`up -d --no-deps --no-build --pull never --force-recreate SERVICE`. It checks
new container identity, image, config and mounts, allowing up to four minutes
for three consecutive stable observations two seconds apart. A failed rollout
retags the exact previous local ID, re-runs the scoped operation if necessary
and verifies recovery. Pull/tag operations affect the shared local image cache;
never run another updater, deployer or prune concurrently. The lock coordinates
only users of the same state directory, not unrelated Docker writers.

## Schedule and recovery

Example **user** units expect the binary in `~/.local/bin`, allowlist under
`~/.config/hemodock-update/allow.json` and systemd-managed private state under
`%S/hemodock-update`. The timer runs daily at **02:07 America/New_York** with
no catch-up or randomized delay. A missing local 02:07 at spring DST is skipped.
No units are installed or enabled by building. Review the scope, run a dry run,
and retire any competing schedule before enabling this timer. The user manager
must run at the scheduled time.

Each run creates a new fsynced `session-*.jsonl` file, also printed to stdout.
`at` is Unix seconds. Inspect each target's outcome; a missing final `completed`
is not a success. Raw engine output and rendered environment are not logged.
A durable `pending` hard link to the session receipt precedes recreation.
Interrupted or failed recovery blocks the next session instead of replaying the
action. Read the latest `replacing` record in `pending` (on older versions the
marker is empty; find the original session log), verify the old and candidate
IDs, tag, mounts and actual service health, repair manually if necessary, then
remove **only** `pending`
when the service is known good. Archive receipts separately as needed.