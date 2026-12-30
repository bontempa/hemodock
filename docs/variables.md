# Shared Compose variables

On this machine, open **More → Variables**. Add a name and value, choose the exact stacks and save. A note is visible to managers. To reuse a name with another value, add a separate entry with no overlapping stacks. A bare stack name means this machine; `server/stack` means that exact pair. Only plain variables may be given to every stack. Assignment does not enable unsupported remote deployments.

Use standard Compose interpolation, for example:

```yaml
services:
  database:
    image: postgres:17
    environment:
      POSTGRES_PASSWORD: ${DB_PASSWORD:?set DB_PASSWORD}
      POSTGRES_DB: ${DB_NAME:-app}
```

Hemodock does not rewrite the file, set its own process environment or append anything to `.env`. A Docker CLI child for this stack receives `NAME=value` in its environment. Compose uses that before the service environment and environment files. The page and check/deployment output flag shadowed names, not their values. Outside Hemodock, provide the same values to Compose yourself. A variable is **not** automatically an environment variable inside a container: reference it in `environment` as above.

Changing a value does not change running containers. The page compares a keyed digest of the values with the last recorded deployment for each stack. **Deploy now** starts the normal deployment (including pulling images) only after confirmation. A restart does not apply a new environment. The comparison is not a live Docker inspection: it cannot detect changes made outside Hemodock or identify which services actually use each variable.

## Missing values

New projects fail checking or deployment when Compose would silently interpolate an unset name as empty text. A default (including an explicit empty default) is allowed. An existing Docker project or previously deployed Git source gets a warning instead, unless Hemodock removed or withdrew that name from it. Explicit required expressions such as `${NAME:?message}` still fail in Compose. Use them to reject **empty** as well as absent values. An assignment containing an empty plain string is not an unset variable. A supplied service or file value can still satisfy a withdrawn assignment.

This check uses the installed Compose's own `config --quiet` diagnostics. In Compose 2.40.3 and 5.8.1 `config --variables` returns a table (name, required flag, default, alternate) but an empty default looks the same as no default and inactive nested expressions also appear. The diagnostics distinguish these cases without printing resolved configuration. Stop, restart and take-down do not enforce this check. For invalid files use the existing confirmed label-based take-down. Repair a damaged settings file rather than replacing it with an empty one.

## Access and limits

- Unrestricted MANAGE accounts can list variables and change plain values. ADMIN is required to add, change, assign or remove secrets. A secret is write-only in the list and editor, including for administrators. A blank change keeps the old secret. Use the CLI for byte-exact multiline input. Keep notes and names public.
- The private `conf/variables.json` file is **not encrypted**. It is written with mode 0600, under a separate writer lock, by atomic replacement. The account running Hemodock can read it; protect backups and any interrupted temporary files accordingly. A damaged file prevents normal checks and deployment. No secret value goes into the deployment digest record.
- Process arguments do not carry values. The same OS user can read the environment through `/proc` while Docker and its children run. Docker retains resolved container environment values: `docker inspect` can expose them. Treat everyone with Docker, shell, or MANAGE access as able to obtain them via container details or by changing a stack to print a value. This is **not** a secret vault or a security boundary against malicious Compose files. Use secrets only in fields meant for private data, not names, paths, image references, labels or commands. Container logs and arbitrary transformations are not safe places for secrets.
- Hemodock's detail panel normally lists environment names only. Stored secret matches are masked in detail responses and configurations with matching values are withheld rather than returning a destructive placeholder to the editor/export. Search and history do not index container environment values. Redaction only knows current values; rotate credentials if they have been disclosed. Never paste secrets into the Compose editor or a tracked `.env` file: those files have their own version history.
- Use ASCII identifiers up to 128 bytes. Program-control names such as `PATH`, `HOME`, `LD_*`, `GIT_*`, `SSH_*`, `DOCKER_*`, `COMPOSE_*`, `HEMODOCK_*` are reserved. `*_PROXY` must be plain. Values are UTF-8 without NUL, up to 32 KiB each, 512 KiB total. Secrets must contain at least four characters so masking does not make ordinary messages unreadable. Up to 256 variables, 128 targets per variable and 512 bytes per note. The settings document is limited to 4 MiB.

See the [command reference](commands.md#shared-variables) and [HTTP reference](api.md#shared-variables).

## Duplicate, rename and recovery

**Duplicate** never gives a copy access to an original's variables. Assign the same names to the new stack first; the values can differ. **Rename** needs an unused project and folder. A different assignment of the same name blocks the move. The web session needs administrator rights for rename or recovery if either stack has secrets. The local CLI is trusted.

After reserving the folder, Hemodock temporarily supplies the variables to both names. It removes the original assignments it moved only after startup checks pass. Variable edits can report “busy” during a move; retry after it finishes. After interruption, [recover the rename](stacks.md#duplicate-or-rename) before making more changes. Recovery removes only its own temporary grants. It does not undo later edits or recreate a removed assignment. If a required value is now missing, repair the assignment explicitly before retrying recovery. Check pending history separately.
