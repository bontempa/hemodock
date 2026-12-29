# Manage Docker resources

Use **Create** with a local image. Pull it first if necessary. Check the command, user, environment, ports, restart policy, mounts and resource limits. Creation starts the container. A start failure triggers an attempt to remove it. Host mounts, devices, added capabilities and privileged mode can expose the host.

## Filter container logs

Open a container’s **Logs** tab and choose **stdout** or **stderr** from **All streams**. The stream filter and text search work together on the loaded lines, even when **Follow** is off. Copy and download include only the visible lines. To look further back, increase **Log lines**. A container with a TTY combines both streams, so its output appears under **stdout**.

## Change a container

Use the [stack editor](stacks.md) for Compose containers. For a standalone container, **Edit and recreate** replaces the container, not just its settings. The editor can display environment values. Keep the page private.

1. Back up data. Changes in the old container's writable layer are lost on success. Check mount sources and shared storage before proceeding.
2. Pull the desired image. Review inherited settings. Changing images can change defaults. If the old image is unavailable, review the merged settings before accepting `--keep-defaults` with a JSON edit.
3. For an image-only change use `container recreate NAME --image REF [EXPECTED_ID]`. Supplying the full expected container ID guards against a name changing hands.
4. hemodock stops a running original, renames it, creates the replacement and moves it into place. A stopped container stays stopped unless you request a start. A started replacement must pass its health check or stay running for ten seconds without one. Only then does hemodock remove the original.

Replacement refuses unstable states, auto-removal and dependencies such as another container using its network namespace or volumes through `volumes_from`. A failure before completion triggers an attempt to restore the original name and running state. This doesn't undo writes to shared data.

If interrupted, wait for the worker to stop. Don't rename or delete either container. Check pending replacements and Docker, then run `container recover NAME` with the same state and socket. Recovery restores the original if present. If removal already finished, it can recognize the committed replacement. For an interrupted [update](updates.md), run `update resolve` **after** container recovery.

## Images and networks

Pull with Docker's saved registry credentials or paste a Dockerfile to build. No local build directory is sent. Don't paste secrets. A pull or build can move a tag. Review image layers and users before tagging or removing an image.

Create a network, then connect or disconnect containers by name. Disconnecting can break access immediately. Remove unused networks and volumes individually. An in-use check can include stopped containers.

## Back up and restore a volume

1. On the Docker host, make sure `alpine:latest` is already present. The temporary helper runs without networking and won't pull it. Use an absolute state path without commas or double quotes.
2. Stop writers or use the application's own consistent backup procedure. The helper mounts the source read-only but doesn't pause the application. A live database copy can be inconsistent.
3. Run `volume backup NAME`. List archives with `volume backups`. Protect the `.tar.gz` files under `backups/volumes` in state and copy them off the host.
4. Use `volume restore NAME ARCHIVE` with a trusted archive name. Restore creates a missing volume or requires an empty, unused one. Test the restored data before switching the app. A failed extraction can leave partial files.

## Remove only what you selected

Review `system df` before using `system clean` with its item IDs. Clean-up rechecks selected stopped, created or dead containers, unused images with at most one tag, unused local non-default networks and unused volumes. It never prunes. A later refusal doesn't undo earlier removals.

**Unused doesn't mean disposable.** A volume can hold a stopped stack's only copy of its data. For clean-up with volumes, type `delete` on the page or append `--confirm=delete` locally. Removing a single volume on the page, or volumes during a stack take-down, asks for the same word. `volume rm NAME` on the command line has no prompt. Container removal can also delete anonymous volumes if requested. See [stack take-down](stacks.md) for its separate volume option.
