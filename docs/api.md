# HTTP reference

Use the administrative listener. Uppercase path segments stand for values. In token mode use a session cookie or `Authorization: Bearer TOKEN` with the start-up token or a personal key. See [accounts](accounts.md) for scope restrictions and [servers](servers.md) for `?server=NAME`.

Send `Content-Type: application/json`, `X-Hemodock: 1` and a Content-Length on POST. A supplied Origin must match the Host, including port. Ordinary LAN POSTs require the exact HTTP Origin. [Git hooks](git.md) use their own credentials instead of the POST marker and session. No chunked requests. Headers are limited to 8 KiB, bodies to 1 MiB and login bodies to 4 KiB.

Permissions are minimum roles. **Operator** needs `--allow-actions`. **Manager** and **administrator** operations need that plus `--allow-manage`. **Shell** operations need actions plus `--allow-shell`. Personal routes need a direct sign-in, not an API key. Account routes, login and logout are absent in LAN mode.

A job response of 202 means accepted, not finished. Check jobs or subscribe to the `job-ID` topic. Don't repeat an uncertain change. Check [pending tickets](operations.md) first.

## Sign-in and monitoring

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /`, `GET /health`, `GET /version` | Public | Page, health and version. LAN loopback only serves health on the first two paths. |
| `POST /login` | Public | Send `token` or `name`, `password` and optional `code`. For 202, repeat with the returned `id` until complete. |
| `POST /logout` | Viewer | End the cookie session. |
| `GET /api/overview`, `GET /api/icons` | Viewer | Dashboard and icon data. |
| `GET /api/images`, `GET /api/volumes`, `GET /api/networks` | Viewer | Resource lists. |
| `GET /api/containers`, `GET /api/stacks` | Viewer | Remote lists only. Locally use overview. |
| `GET /api/containers/NAME` | Viewer | Container details. |
| `GET /api/containers/NAME/logs` | Viewer | Optional `tail` from 1 to 5000. |
| `GET /api/metrics`, `GET /api/history` | Viewer | Prometheus text or completed actions. |
| `POST /api/search` | Viewer | Send `scope` (containers, stacks, images or history) and `query` (1 to 128 bytes). |
| `GET /api/job`, `GET /api/jobs` | Viewer | One current or recent job, or the list. Use `GET /api/job?id=ID` to track the ID returned with `202`; it returns `null` if no job is visible under that ID. |
| `GET /api/stream` | Viewer | Server-sent events. Set `topic` to `events` or a job, log or terminal topic. Terminal requires shell and ownership. |
| `POST /api/containers/NAME/start`, `POST /api/containers/NAME/stop`, `POST /api/containers/NAME/restart` | Operator | One container. |
| `POST /api/stacks/NAME/start`, `POST /api/stacks/NAME/stop`, `POST /api/stacks/NAME/restart`, `POST /api/stacks/NAME/deploy` | Operator | One stack. Deploy locally only. |

The browser tracks one accepted action at a time per tab. Other tabs can
submit actions independently, subject to server admission.

## Accounts and SSH connections

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /api/users/me` | Personal | Profile, sessions and keys. |
| `POST /api/users/end`, `POST /api/users/key`, `POST /api/users/revoke` | Personal | End a session, issue or revoke a key. |
| `POST /api/users/setup`, `POST /api/users/confirm`, `POST /api/users/password` | Personal | Named account: start enrollment, confirm or change password. |
| `POST /api/users/finish` | Personal | Poll a password operation with its `id`. Original permission still applies. |
| `GET /api/users/list`, `GET /api/users/audit` | Administrator personally | Profiles or audit records. |
| `POST /api/users/add`, `POST /api/users/role`, `POST /api/users/disable`, `POST /api/users/remove` | Administrator personally | Manage accounts. Set `disabled` to false to re-enable. |
| `POST /api/users/reset-password`, `POST /api/users/reset-two-step` | Administrator personally | Reset credentials. |
| `GET /api/servers` | Viewer | Server cards. Administrator permission adds configuration. |
| `POST /api/servers/scan`, `POST /api/servers/add`, `POST /api/servers/edit`, `POST /api/servers/test`, `POST /api/servers/remove` | Administrator | Scan host key, manage or test a connection. |

## Containers, terminals and storage

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /api/control/pending`, `GET /api/control/config/NAME` | Manager | Interrupted replacements or local editor settings. |
| `POST /api/control/start`, `POST /api/control/stop`, `POST /api/control/restart` | Operator | Send `name` and optional `others`. A batch stops at the first failure. |
| `POST /api/control/pause`, `POST /api/control/unpause`, `POST /api/control/kill` | Operator | Suspend, resume or signal (`value`). |
| `POST /api/control/create`, `POST /api/control/recreate`, `POST /api/control/recover`, `POST /api/control/rename`, `POST /api/control/rm` | Manager | Create, replace, recover, rename or remove. |
| `POST /api/terminal/follow`, `POST /api/terminal/processes` | Viewer | Send `containers`. Processes accepts one name. Returns a stream topic. |
| `POST /api/terminal/open` | Shell | Send `container` and optional `user`, `shell` or command array. |
| `POST /api/terminal/ID/input`, `POST /api/terminal/ID/resize`, `POST /api/terminal/ID/close` | Shell owner | Base64 `data` with increasing `seq` from 1, `cols` and `rows`, or close. |
| `GET /api/inventory/image/history`, `GET /api/inventory/image/users`, `GET /api/inventory/volume/users`, `GET /api/inventory/network/users` | Viewer | Set `name` to an image ID or resource name. |
| `GET /api/inventory/volume/backups` | Manager | Archive names. |
| `GET /api/inventory/system/df` | Viewer | Disk use. Poll again after 202. |
| `POST /api/inventory/image/pull`, `POST /api/inventory/image/build`, `POST /api/inventory/image/tag`, `POST /api/inventory/image/rm` | Manager | Build takes `dockerfile`. Tag takes `value`. |
| `POST /api/inventory/volume/create`, `POST /api/inventory/volume/rm`, `POST /api/inventory/volume/backup`, `POST /api/inventory/volume/restore` | Manager | Restore takes archive name in `value`. Removal needs `confirm` set to `delete`. |
| `POST /api/inventory/network/create`, `POST /api/inventory/network/rm`, `POST /api/inventory/network/connect`, `POST /api/inventory/network/disconnect` | Manager | Use `value` for the container. |
| `POST /api/inventory/system/clean` | Manager | Selected `ids`. For volumes add `confirm` set to `delete`. |

## Files, apps and Git

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /api/files`, `GET /api/files/STACK` | Viewer | Project catalogue or file metadata. |
| `GET /api/files/STACK/show`, `GET /api/files/STACK/versions` | Manager | Supply file `id` in the query. Show also accepts `version`. |
| `GET /api/files/STACK/volumes`, `GET /api/files/STACK/result` | Manager | Project volumes or validation result by `key`. |
| `POST /api/files/STACK/check-new`, `POST /api/files/STACK/create`, `POST /api/files/STACK/create-deploy` | Manager | Validate, save or save and deploy new text. |
| `POST /api/files/STACK/check`, `POST /api/files/STACK/save`, `POST /api/files/STACK/deploy`, `POST /api/files/STACK/restore` | Manager | Use file `id` in the query and current `sha` in the body. Restore also needs `version` in the query. |
| `POST /api/files/STACK/down`, `POST /api/files/STACK/delete` | Manager | Take down or delete a managed folder. Take-down with `volumes` needs `confirm` set to `delete`. |
| `GET /api/templates` | Viewer | Built-ins. Management adds custom apps. |
| `POST /api/templates/save` | Manager | Append custom apps. |
| `GET /api/git` | Viewer | List sources. |
| `GET /api/git/NAME/diff` | Viewer | Saved preview. |
| `POST /api/git/NAME/add`, `POST /api/git/NAME/edit`, `POST /api/git/NAME/remove` | Manager | Setting or clearing credentials or webhook secrets requires administrator permission. |
| `POST /api/git/NAME/check`, `POST /api/git/NAME/deploy`, `POST /api/git/NAME/rollback` | Operator | Takeover with `confirm_replace` requires management. |
| `POST /hooks/git/NAME` | Webhook credential and actions | Push notification. |

## Updates, alerts and schedules

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /api/updates`, `GET /api/updates/available` | Viewer | Update status or eligible names. |
| `POST /api/updates/check`, `POST /api/updates/resolve` | Operator | Send `{}` to check or settle an interruption. |
| `POST /api/updates/apply`, `POST /api/updates/batch`, `POST /api/updates/rollback` | Operator | Send `target`, `names` and current `stamp`. Batch uses `all`. |
| `POST /api/updates/policy`, `POST /api/updates/schedule` | Manager | Set policy or check interval and timeout. |
| `GET /api/alerts` | Viewer | Rules, channels and incidents. |
| `POST /api/alerts/rule`, `POST /api/alerts/remove-rule/NAME`, `POST /api/alerts/mute`, `POST /api/alerts/unmute` | Manager | Manage rules or mute for a number of minutes. |
| `POST /api/alerts/channel`, `POST /api/alerts/remove-channel/NAME`, `POST /api/alerts/test/NAME` | Administrator | Configure or test delivery. |
| `GET /api/schedules`, `GET /api/schedules/status` | Viewer | Plans and runs or scheduler warning. |
| `POST /api/schedules/next` | Viewer | Preview a JSON cron string. |
| `POST /api/schedules/add`, `POST /api/schedules/edit`, `POST /api/schedules/remove/NAME` | Manager | Saving command steps also requires shell. |
| `POST /api/schedules/run/NAME` | Operator | Highest step permission applies: manager for backup, shell for exec. |
