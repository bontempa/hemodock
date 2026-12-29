# Check and apply image updates

Checks compare a running container's image digest with the registry digest for the same tag. They don't choose a new version tag or pull the image. Pinned digests and IDs aren't upgrade candidates. Local images and failed lookups can lack a comparable digest. Check Docker registry sign-in if access fails. Rate limits can pause lookups for two hours.

Run `update check` to refresh the list. `--only` takes container names and replaces the saved list with that subset. Automatic checks default to every 12 hours, with a start-up delay and some variation. Checks can run even without web actions. Set the interval to 0 to stop scheduled checks and automatic updates.

## Choose a policy

Set a policy for a stack or standalone container. A container label such as `hemodock.update=off` overrides the mode. An unrecognized nonempty value means off.

| Mode | What happens |
|---|---|
| `off` | Default. No automatic replacement. Checks and manual updates remain available. |
| `notify` | Availability is visible. No automatic replacement. To get a message, add an *Update available* [alert rule](alerts-and-schedules.md). |
| `auto` | Apply eligible updates when actions and management are enabled. |

For automatic changes, select local weekdays and hours (end excluded). Set a delay in whole days since the digest was first seen. Skip tags with comma-separated names or patterns using `*`. Manual application doesn't wait for this window.

## Review the restart list

Use `update apply NAME` for a project or standalone container. Batch updates cover eligible Compose rows, not standalone containers. A project can have several candidates. They run in order, not as a single transaction.

Compose updates require readable, consistent sources and single-container services without a build. Sharing a network namespace, IPC, PID space or volumes from another container can require restarting dependents. This isn't ordinary membership of the same bridge network. Review the group. External dependents or fixed container IDs can block replacement.

The worker keeps a backup tag, pulls and checks the image, then recreates the service and affected dependents. It checks running state, image identity and Docker health where configured. The Compose group shares a health deadline (default 120 seconds). Standalone updates use [container replacement checks](containers.md). Without a Docker health check, running doesn't prove the app is ready.

## Roll back or recover

On startup or health failure hemodock tries to restore the old image and verify it. A failed digest can be held back. If rollback fails, automatic changes stop. Check update history and inspect the running image. `update rollback [NAME]` selects the latest eligible successful update, not a whole batch. Keep the previous image available. Later successes can remove older, unused backup tags created by hemodock. Rolling back doesn't restore data or old Compose files.

If interrupted, stop submitting changes. Inspect Docker, the update history and `history-pending`. Wait for workers. **Run `container recover NAME` first if a replacement is pending.** Then run `update resolve`. It compares live state with the saved attempt. It can repair a local tag and settle the matching claim without restarting containers. An interrupted rollback that is still on the pre-rollback image is not a new successful update and is not a new rollback source. Review unresolved or uncertain results and check again before applying anything. See [history recovery](operations.md) for remaining tickets.
