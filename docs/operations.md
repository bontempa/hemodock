# Run and recover hemodock

Keep state on trusted local storage. Back up the complete directory, including configuration, secrets, Git data, versions and history. Also back up external project files and application data. History export alone isn't a server backup.

## systemd and HTTPS

For a user service, follow [the sample unit](../contrib/hemodock.service). Install the binary and create the token at the paths in `ExecStart`. Adjust the command and resource limits for your host. Keep `UMask=0077` and **`KillMode=process`**. Otherwise restarting the service can kill an active deployment. Stopping the server doesn't establish that detached jobs have finished.

For an HTTPS reverse proxy, use token mode. Keep the backend on loopback, terminate TLS at the proxy and set `--secure-cookie`. Add the browser hostname with `--allow-host` (example: `dock.example.org`). Forward the original Host with any non-default port, Origin, cookies, authorization and `X-Hemodock`. Don't rewrite webhook bodies. Preserve Content-Length and disable response buffering for event streams. Restrict access at the proxy. Host checks aren't authentication.

## Passwordless LAN mode

Use direct HTTP only on an isolated network where you trust **every device**. Replace the token option, not just the bind address. Example with shell variables:

```sh
hemodock serve --bind "$LAN_IPV4" --passwordless-lan "$INTERFACE/$PREFIX" --port 9121
```

Use the exact RFC 1918 address and numeric prefix length (16 to 30) on an active broadcast interface. Linux checks the address and mask, pins the socket with `SO_BINDTODEVICE`, and checks each accepted socket's device, local address and actual IPv4 peer before HTTP. Only other hosts on that subnet qualify. Reconfigure after an address or mask change.

No wildcard, proxy, `--allow-host`, `--secure-cookie`, login, logout or token fallback. **Never forward this port or put it behind NAT or a proxy.** A subnet relay can make outside traffic look local. Use the numeric IP and port in the browser.

Every eligible device can read logs and inventory. Actions aren't enabled by LAN mode alone. `--allow-actions` grants everyone Docker controls including deployment, with root-equivalent risk. Adding `--allow-manage` enables editing and deletion. Adding `--allow-shell` enables commands inside containers. There's no per-person protection.

Ordinary POSTs require JSON, `X-Hemodock: 1` and the exact `Origin: http://IP:PORT` (omit port 80). Authenticated [webhooks](git.md) have separate checks. These browser checks don't stop a malicious LAN device.

A second listener on `127.0.0.1` at the same port is mandatory. Only requests from `127.0.0.1` with the matching numeric Host get `ok` on `GET /` and `GET /health`. No dashboard, API, metrics, search, POST or other route works there. Either bind failing stops startup. Local health doesn't test LAN reachability.

## Pending actions

Recorded actions reserve tickets before execution. History shows completed events only. A pending non-terminal job can block another non-terminal job of the same kind and target even after restart. Don't assume the queue protects related resources or CLI work.

For a completed batch, history records each target separately: success, failure, or
skipped (`container-skipped`, prefixed by `remote-` on remote servers). Skipped
means the action was not sent. A worker interrupted before recording its batch
outcomes can still leave a pending ticket; inspect every target before resolving it.

1. If completion is uncertain, **don't repeat the action**. Docker may already have succeeded. Stop submissions, wait for detached workers and recheck `history` and `history-pending`. The latter shows whether a worker claimed each ticket.
2. Inspect Docker independently. Use [container recovery](containers.md) before [update recovery](updates.md) if both apply. Check the pending list again.
3. Only for a known remaining outcome run `history-resolve TICKET ok` or `history-resolve TICKET failed` locally. This records the outcome once without executing it. Elapsed time includes recovery. Resolution refuses while a worker holds a lease. Leave unknowns pending.

## Migrate legacy JSON Lines history

Stop all older servers, detached jobs and CLI writers first. Never mix versions in one state directory. Use a trusted path without symlinks owned by the service user. The history directory needs mode 0700, history files 0600 and one link. Linux needs `openat2` support.

Back up the directory. As the service user, redirect `hemodock --state DIR history-export` to a **new private file outside DIR**, never to the live `history.jsonl`. Any first history operation can migrate the file. No Docker call is needed.

Blood's `bsqlite` imports valid events in file order, including duplicates, in one transaction. Invalid UTF-8 or over 64 MiB stops import. Malformed nonempty lines count as rejected. Check the `hemodock_v2` row against the backup: byte count, Base64 SHA-256 digest, imported, rejected, total and pending counts. Compare the full export before enabling writes.

The importer closes, reopens and compares rows before atomic rename. Only `actions.db` is authoritative after publication. It doesn't update `history.jsonl` or the obsolete `history.db`. Legacy edits aren't merged.

Keep `actions.sealed`, `actions.db` and any `actions.db-*` together. An unexpected `actions.import*`, missing member, unsafe path, failed validation or lock timeout is an error. **Never delete a seal or journal or fall back to appending JSON Lines.**

After interrupted initial migration, stop writers and save the entire directory. Only if you've verified no actions were accepted, restore the original backup to a fresh directory and repeat. Otherwise restore a verified complete database backup.

## Roll back to a legacy history reader

Stop every writer and resolve pending work first. Set `DIR` to the current state, `NEW` to a fresh path and `OLD_BINARY` to the legacy program. Export all completed rows oldest first. This transfers action history only. Older versions may reject newer event kinds.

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

Check every exit status. Stop on any difference. Switch the old version to `NEW` only after comparison. Retain `DIR` unchanged. After legacy writes, migrate `NEW` when returning, never reopen the stale database in `DIR`.

## App checks and observations

Leave `HEMODOCK_HEALTH_URL` unset to disable app checks. Otherwise use a trusted Homepage backend with numeric IPv4 and explicit port, for example `http://127.0.0.1:9000/api/app-health`. HTTP only, no redirects, credentials or cookies. Keep it on a trusted network. Local overview requests share a 15-second cache including errors. A miss allows 250 ms of network time. There's no extra listener or polling timer.

Example response (Unix seconds, 8 KiB maximum including headers):

```json
{"at":1700000060,"apps":{"plex":{"ok":false,"since":1700000000,"last_ok":1699999970}}}
```

Exact container names: `plex`, `jellyfin`, `sonarr`, `radarr`, `prowlarr` and `nzbget`. Unknowns stay null. Failure duration is at check time. Missing, invalid, future, failed or stale readings (over 90 seconds) aren't fresh failures. Only fresh failures count toward attention. They don't change Docker health, grant actions or restart anything.

The page combines actions with up to 100 in-memory observations across up to 2048 tracked names. Overview requests can miss brief or offline changes. Docker times are observation times. A nonzero exit doesn't explain why. App events need a change between known states, dated by `since` when available. A gap or clock reset isn't an event.

For same-name replacements seen within two minutes, compare available CPU and memory readings within two minutes either side. Missing readings stay unknown. A changed image ID isn't proof of deployment or a performance change.

## Prometheus and history search

Scrape `GET /api/metrics` on the administrative listener with unrestricted viewer access. Gauges cover container count, running and unhealthy states, CPU cores, working set and finite memory limit in bytes. The only label is `container`. Missing values are omitted, not zero. Removed containers disappear on the next scrape.

Local cgroup v2 samples run every five seconds. The graph retains 120 readings. One CPU core is 100%. Memory excludes inactive file cache.

`history` and `GET /api/history` show up to 200 completed actions. `history --search TEXT` matches a literal case-insensitive substring before limiting results. Search target, action, kind, source, result (`ok`, `done`, `failed`, `skipped`), timestamp or duration. If server search fails, local filtering can only see loaded rows.
