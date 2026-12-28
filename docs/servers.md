# Connect another Docker server over SSH

hemodock forwards a local Unix socket through SSH to the other machine's Docker socket. It doesn't install an agent. Treat the remote login as root-equivalent. Only connect to hosts you trust.

## Set up the connection

1. Install `ssh` and `ssh-keyscan` on the hemodock machine. Enable SSH with an Ed25519 host key and Unix socket forwarding on the remote host. The remote user must be able to use Docker's socket.
2. Arrange non-interactive key authentication for the service account. Use an absolute key path if needed. Keep the state path short, absolute and free of spaces. The forwarded socket path must fit in 107 bytes.
3. In the servers view, scan the host key. Compare the SHA256 fingerprint with the remote administrator or a trusted console. **Don't trust the scan alone.** Save only after they match. Web configuration and tests require administrator permission.
4. Test the connection. If the key changes, verify the reason independently before editing the saved server. Connections use strict host key checking. Agent forwarding is off.

Example using invented names. The add step requires the independently verified fingerprint in the variable:

```sh
hemodock server scan orchard dockuser node.example.org
hemodock server add orchard dockuser node.example.org \
  --fingerprint "$VERIFIED_FINGERPRINT"
hemodock server test orchard
hemodock --server orchard ps
```

SSH defaults to port 22 and the remote socket to `/var/run/docker.sock`. See [commands](commands.md) for key, port, socket and disable options. Removing a connection doesn't stop the remote containers.

## Remote limits

The web server collects snapshots and Docker statistics over SSH. Check the age before acting. Use the server selector or `?server=NAME`. Stack-limited accounts can't select remote hosts.

- Both interfaces support inventory, log snapshots and start, stop or restart for containers and stacks. Remote stack actions operate on existing members, not Compose files.
- The API also supports remote details, search, metrics and container controls. Resource changes such as image pulls and network connections can target the remote socket. Container editor configuration, detailed inventory reads and volume backup and restore require the local machine.
- The CLI's `--server` supports only the lists, logs and basic actions above. It doesn't redirect other commands. History and job tracking belong to the managing server.
- Run Compose deployment, file editing, Git, apps, image updates, alerts, schedules, process streams, live logs and shells on the Docker host itself. Remote overviews don't include local app checks or observations.
