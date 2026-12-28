# Give someone access

Start in token mode. Use the start-up token to sign in as `admin`. To manage other accounts on the page you need both `--allow-actions` and `--allow-manage`. Alternatively use the local [user commands](commands.md) with the same state directory. Choose a lowercase account name other than `admin` or `lan` and a password of 12 to 512 bytes.

## Choose a role

Roles include the roles above them. The server checks the switch for each operation, even for administrators.

| Role | Adds | Required switches for those operations |
|---|---|---|
| `viewer` | Inventory, details, logs, processes, history and monitoring | None |
| `operator` | Start, stop, restart, pause, signal, deploy, apply updates and roll back | `--allow-actions` |
| `manager` | Edit files, manage resources and Git sources, set policies, rules and schedules | Actions and `--allow-manage` |
| `shell` | Run commands in containers | Actions and `--allow-shell` |
| `administrator` | Manage accounts, audit access, SSH servers, Git secrets and alert channels | Actions and management |

These aren't isolation boundaries. An operator can deploy changed files. A manager can create a container with host mounts even if the shell switch is off.

## Restrict an account to stacks

Supply exact local project names when adding or changing a role. **An empty list means all stacks and no scope restrictions.** Changing a role replaces the list. Restrictions apply even to administrators and their keys.

- The overview retains host name, capacity, versions and access flags. It shows only matching stacks, their containers and usage. Container detail and log snapshots are available. Logs and paths can reveal secrets.
- Search covers visible containers, stacks and stack history. History filters the newest 200 matching actions by stack name. Actions on other servers are recorded with kinds such as `remote-stack` and never appear. It also excludes container events because names can be reused.
- Jobs and event streams include local stack jobs and container jobs tied to an allowed stack. Jobs without that association, including bulk container jobs, are hidden. Job output can be sensitive.
- With operator permission, start, stop or restart those containers and stacks, or deploy those stacks. There are no other Docker controls for limited accounts.
- Personal account functions remain available. They cannot browse other accounts, audit records, remote servers, standalone containers, images, volumes, networks, icons or metrics. They cannot see app checks or observations, stream live logs or processes, or open shells. Files, apps, Git, updates, alerts and schedules are also unavailable.

## Protect sign-in

In **My account**, start two-step setup. Enter the secret in an authenticator app. Confirm with your current password and a six-digit code. Codes change every 30 seconds. Keep both clocks correct. Store the ten single-use recovery codes offline. Use one instead of the authenticator code if needed. If you lose both, ask an administrator to reset two-step sign-in and enroll again.

Sessions last up to 12 hours and end on server restart. End other sessions from your account. Account changes such as a new role, password reset, disabling or resetting two-step sign-in invalidate sessions and remove that person's API keys. Enabling two-step sign-in keeps the current session and doesn't revoke existing keys.

## Scripts and audit

Create a named key, choose your role or lower and set an expiry if desired. Copy the secret when issued. Use it as a bearer credential. Keys inherit stack restrictions and can't use account routes. Revoke unused keys. Personal settings and keys don't require Docker actions to be enabled.

The start-up token still works after creating users. It doesn't require a second factor. To rotate it, create a new private file and restart with that file. Review and revoke old administrator API keys separately.

In **People**, administrators can review the audit log. It reads `audit.jsonl` in the state directory. It records events such as sign-ins, account changes and shell openings, not every keystroke. Logging is best effort. At 1 MiB the file rotates to `.1`. The page reads the current file only. See [operations](operations.md) for the separate action history.
