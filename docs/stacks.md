# Edit and deploy a Compose stack

The stacks list uses Compose labels on existing containers. A stopped container still counts. The file catalogue can also find saved projects after take-down. Use the editor on the machine that holds the files. Editing requires management permission.

## Start a project

Choose a new project name and paste Compose text, pick an app or convert a `docker run` command. New projects use `compose.yaml` under `--stacks` or the state directory's `stacks` folder. Use a dedicated folder. The name and project folder must be free.

The catalogue includes built-in apps. Managers can also save custom entries. `template save` appends a JSON array of objects with `name` and `text` (Compose YAML). Names must be unique, ignoring case. Review image sources, ports, mounts and passwords before deploying. Don't store secrets in shared templates.

Conversion replaces the editor text. It doesn't run the command. Check the result against the original, particularly unsupported options, shell quoting, environment values, named volumes and external networks.

## Check, save and restore

1. Open a listed Compose file, `.env` or project environment file. Existing stacks can live outside `--stacks`. An external environment file from Compose labels can affect validation but isn't editable here.
2. Use **Check**. The editor validates a private copy with Compose config. It refuses invalid YAML, unsafe alias expansion, top-level `include`, service `extends` and `label_file`. Files must be UTF-8, at most 1 MiB and regular files without extra hard links. Editable paths must resolve inside the project. File names containing commas or dollar signs and paths with `..` components are refused. The entire web request, including JSON quoting, must fit in 1 MiB.
3. Save without deploying to change only the files. If the file changed since you opened it, copy your work and reload. Replacement checks permissions and keeps up to 50 previous versions per file under `versions` in state. These copies may include secrets.
4. Review an older version and restore it to disk. Restore validates the text and doesn't deploy. Back up bind mounts and volumes separately.

**Save and deploy** saves first, then runs Compose up in detached mode. A failed deployment can leave the edited file on disk. A normal `stack deploy` instead reads the current files, pulls images while ignoring buildable services, then runs up without building. Pull failure stops the up step. Some images may already have downloaded. New and stopped services can start. Missing, unreadable or inconsistent project files can block deployment.

Drift warnings compare project labels, replica hashes, and (on the configured local Docker socket) the service hashes from `docker compose config --hash '*'`. The Overview checks in the background at most once a minute; it does not treat timestamps as evidence or show rendered configuration. **Compose configuration not verified** means no current comparison is available, such as during the first scan, on SSH servers, for unsupported Compose inputs (such as imports, label files or unverified environment file paths), or when hashes are missing. **None observed** means all observed regular containers matched their service hash. This does not check new services without containers, image freshness, mounted files or runtime overrides.

## Take down or delete

Normal take-down runs Compose down. The fallback also removes orphans. If validation fails on an active project, the extra confirmation (`--confirm-invalid` locally) allows removal by project label. Check every member first.

Volumes stay by default. Selecting volume removal or using `--volumes` removes project-labelled volumes individually after take-down. On the page you type `delete` to confirm, and the list is checked again. This isn't a blanket removal of anonymous volumes. **Back up the listed data first.** A failure can leave a partially removed project.

Delete the managed folder only after take-down. The editor refuses unexpected files or directories and doesn't recursively erase bind mounts. Saved versions remain. See [commands](commands.md) for the local forms.
