# Sign in to a registry and move images

Open **More → Registries** on the local server. Managers can see saved logins. Administrators can add, test, replace and remove them. Both roles need `--allow-actions --allow-manage`. Use HTTPS to protect passwords in transit. With [LAN passkeys](passkeys.md), the ordinary LAN listener stops at operator, even with a session cookie. Sign in on the separate passkey page to manage logins, transfer images or push. Without passkeys, every admitted passwordless LAN client has the powers enabled at startup.

## Add or replace a login

Choose **Add registry** or **Replace password**. Enter the registry host, optional port, username and a limited access token. Use `docker.io` for Docker Hub. Do not include an image path. On the command line, redirect a protected file or a password manager's output to standard input:

```sh
hemodock registry add ghcr.io USER < token-file
hemodock registry list
hemodock registry test ghcr.io
hemodock registry remove ghcr.io
```

Hemodock calls Docker Engine's `/auth` endpoint without pulling an image. Docker decides whether the registry can use HTTP. A successful login does not prove access to every repository. **Save anyway if unreachable** (`--save-anyway`) allows an offline save, not an authentication rejection. Test the login again once the registry is reachable.

On first save Hemodock copies the Docker CLI settings from `DOCKER_CONFIG` or `~/.docker` into `<state>/docker/config.json`. Subsequent changes affect only this private copy. **The password is encoded, not encrypted.** The service account and anyone who can read its state or backups can recover it. Protect those files. Removing a login doesn't revoke the upstream token or modify external keychains. A per-address file-store override prevents a global helper from silently replacing it. The list shows file logins, not passwords held by external helpers.

Docker and Compose jobs share this configuration, including stack and Git deployments, update checks and pulls. A forwarded socket sends the selected credentials to the other Docker Engine. Only connect servers you trust.

## Export, import or publish

Under **Images**, open the menu for a tagged image. **Download image** saves a Docker archive. **Push** asks you to confirm the destination before publishing. Unqualified names go to Docker Hub. Pushing may replace a remote tag. No update or deployment pushes an image automatically.

Choose **Create → Upload image** to load an uncompressed `docker save` tar. If a local tag could change, review its current and incoming image IDs before confirming. The browser sends the file again. If the archive, destination or a reviewed tag changes, Hemodock asks again before loading. The CLI flag `--replace` explicitly approves all conflicts in that invocation. CLI equivalents:

```sh
hemodock image export registry.example:5000/team/app:v1 app.tar
hemodock image import app.tar
hemodock image import app.tar --replace
hemodock image push registry.example:5000/team/app:v1
```

`POST /api/transfer/image` returns `200` only after the action history is committed. A `409` with `already_loaded: true` is a no-op: do not offer replacement or resend the upload. A `409` with a nonempty `confirmation` requires explicit review. A `503` with `outcome: "uncertain"`, or a lost response, is not safe to retry automatically. Check the image IDs and action history first. If a ticket is pending, an operator should use `history-pending` and reconcile it with `history-resolve TICKET ok|failed` before starting another import.

`tests/image_transfer_durability.py` uses the private, loopback-only browse Engine fixture and synthetic images. It checks HTTP responses, job receipts, durable history and Docker load counts together.

Export accepts several references and a new filename. Import reports `created`, `moved` and `unchanged` tags. Running containers keep their current image. Don't change tags concurrently in another client. Docker doesn't offer an atomic compare-and-load operation. After a failed load, inspect local tags before retrying.

The server streams downloads and stages uploads in an anonymous file. Allow space for the upload, Docker's copy and unpacked layers. Hemodock checks the Docker root filesystem when accessible, otherwise the staging filesystem. It cannot measure remote free space or separate snapshot stores reliably. The browser upload limit defaults to 2 GiB; use `--upload-limit` to change it.

Use tagged, single-platform Docker archives with regular files and plain or gzip layers. The reader limits tar headers, JSON metadata (1 MiB per document), tags (128) and layers (2,048). It rejects ambiguous names, links and conflicting Docker and OCI tag lists. Docker validates and expands the layers. This check does not establish who built an image or whether it is safe to run. Building Hemodock requires zlib headers and the zlib library.
