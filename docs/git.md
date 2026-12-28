# Deploy a stack from Git

Use a trusted repository. Anyone who can change the deployed branch can change what runs on the Docker host. Create a local source named for the Compose project. Use HTTPS, `ssh://` or a `git@` address. The defaults are branch `main`, folder `.` and file `compose.yaml`.

## Configure access

Use the page or pipe JSON into `git add NAME` or `git edit NAME`. Example with an invented repository:

```json
{"url":"https://git.example.org/demo/garden.git","branch":"main","folder":"deploy","file":"compose.yaml","minutes":30,"auto":false}
```

Set `env` to an absolute environment file path if needed. Use `token` for HTTPS or `key` for an absolute SSH private key path. Keep credentials out of URLs and arguments. Protect the state directory: the source list omits secrets but separate settings files contain them. On the page, changing secrets requires administrator permission. `clear: true` clears repository credentials and `disable: true` turns off the hook.

Git uses non-interactive SSH with `accept-new` and `git/known_hosts` under state. Verify and prepopulate host keys before first contact if necessary. Unlike [Docker over SSH](servers.md), this accepts a new host key on first use.

## Review and deploy

Check the source, then review the saved commits and changed file names. Deploy the branch head or a full commit ID on that branch. Compose pulls images and runs up without building. An existing project outside this checkout needs explicit takeover confirmation. Verify its name, files and data first. Use `--confirm-replace` only for an intentional takeover. On the page this requires management permission.

The checkout stays at `git/NAME/ID/current` under state. Relative bind mounts can keep their paths across commits. Keep persistent data out of tracked files. Back up the checkout and application data. Local edits or files that would be overwritten can block a switch. Removing a source doesn't delete the checkout or stop containers.

Rollback redeploys a previously deployed commit from the saved history (up to 20 distinct revisions). By default it selects the previous revision, or the last successful one after a failure. It can't undo writes to volumes, restore external environment contents or freeze moving image tags. Even if the checkout is restored after an error, inspect Docker for partial changes.

## Polling and webhooks

Set `minutes` to 0 to disable polling. Polls and hooks require actions. With `auto` enabled they can deploy when the configured folder has changes. A manual check only fetches and compares. Pause automation before rolling back if you don't want another deployment.

Set a private `secret` of at least 32 characters. Send the unmodified JSON push body to `POST /hooks/git/NAME`. Use HTTPS. Choose the header for your sender:

| Header | Value |
|---|---|
| `X-Hub-Signature-256` | `sha256=` followed by the hexadecimal HMAC-SHA256 of the raw body using the secret |
| `X-Gitea-Signature`, `X-Forgejo-Signature` | Same hexadecimal signature without the prefix |
| `X-Gitlab-Token` | The secret itself, not a body signature |

Only `ref` matching `refs/heads/BRANCH` triggers a check. The worker fetches the branch rather than trusting a commit in the request. Other branches and repeated bodies can return 202 without starting a job. The worker remembers up to 128 delivery digests per source. New pushes within ten seconds can receive 429. Check job history, not just the webhook response.
