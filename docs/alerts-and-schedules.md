# Send alerts and schedule local jobs

Configure alerts and schedules on the machine running hemodock. Neither monitors remote servers. Keep the server running and check the page for warnings, missed runs and failed deliveries.

## Alert rules

A manager can add up to 64 rules. Monitor Docker availability, Docker storage use, failed actions, unexpected stops, repeated starts, unhealthy containers, CPU or memory, and image updates that are waiting. The update rule follows the last [update check](updates.md). Docker and disk rules apply to the host. Other rules can match container or stack names. Leave both lists empty for all. The container label `hemodock.alerts=off` excludes a container from container checks.

CPU can exceed 100% across cores. Memory uses the container limit or host memory. Disk checks use the filesystem holding Docker data. Scans run about every ten seconds when needed. Interruptions to Docker events can hide short-lived problems.

Choose a delay in seconds, reminders in minutes and whether to send an all-clear. A rule sends to all configured channels. Mute pauses ordinary delivery, not monitoring. Test a channel separately.

## Delivery

Administrators can configure and test up to 12 channels. Install curl. Protect channel credentials and choose trusted destinations. Notifications can reveal container names.

| Channel | Settings |
|---|---|
| Webhook, Slack, Discord, ntfy | Destination URL. Prefer HTTPS. Generic webhooks receive JSON with `message`. |
| Gotify | URL and token |
| Telegram, Pushover | Token and recipient |
| Email | SMTP server, port, user, password, sender and recipient |

For email, use `smtp://` with STARTTLS or `smtps://` for TLS from the start. Supply the port separately. TLS is required. Check the server certificate and credentials if delivery fails.

Tests make up to three attempts. Ordinary messages persist with the incident. Failed delivery retries after two seconds, doubling to at most one hour. Messages expire after a day. The queue holds 4096 deliveries. Changing or removing a destination can discard waiting messages. An opening and recovery can merge. **Duplicates are possible** if a receiver accepts a message but hemodock doesn't record success.

## Schedules

Use a five-field cron expression in server local time. Preview upcoming times, especially near clock changes. Example JSON for `schedule add` on standard input, using an invented name:

```json
{"name":"morning-check","cron":"15 6 * * *","steps":[{"action":"check"}]}
```

Each plan has 1 to 32 ordered steps. Start, stop or restart a container or stack. Set `stack` to true for a project, including deploy. Other steps are `check` for image updates, `wait` for 1 to 86400 seconds, `backup` for a volume and `exec` with a container and argument array. Failure stops the plan unless `keepGoing` is true. Earlier steps aren't undone.

Editing requires management. Saving commands also needs shell access. Running needs actions and the highest step permission: management for backups or shell for commands. Command arguments are hidden from readers without shell access. Don't put secrets in arguments.

A running plan blocks another run of the same name. If a slot is busy, the scheduler allows a retry window of up to 15 minutes. It treats overdue work at start-up or more than a minute late as offline. By default it records a miss. With `catchup` it can run once, not replay every missed interval. Missing permissions also cause missed runs. Check recent runs before starting a plan manually.
