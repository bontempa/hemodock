# Passkeys for editing

Passkey mode gives one administrator a set of passkeys, without named accounts. It does not enable any Docker operations by itself. Keep `--allow-actions`, `--allow-manage` and `--allow-shell` limited to the powers you intend to grant. Without `--passkey-origin`, existing sign-in and LAN behavior are unchanged.

**Decide who may claim the first key before enabling this.** In passwordless LAN mode, anyone admitted to the LAN page can start setup while the store is empty. A visitor who can reach only the HTTPS proxy cannot. Use a trusted network: the LAN page and its setup response travel over plain HTTP and can be observed or changed on an untrusted link. In token mode, only someone signed in with the server access token can start setup. The same rules apply immediately after a reset or removal of the last key.

## Configure the listener and HTTPS proxy

Use a private, explicit `--state DIR`, the system `openssl` executable on PATH, and a stable, dedicated DNS name with a browser-trusted certificate. The origin is the browser's exact lowercase `https://NAME[:PORT]`, without a path, final slash, IP address or default port. For development on this machine only, `http://localhost[:PORT]` also works. The host name without its port is the relying party ID. A key store with registered keys cannot switch origins.

For example, suppose the private proxy serves `https://dock.example`. In LAN mode, add `--passkey-origin https://dock.example` to the existing server options. Forward the whole site to **127.0.0.1:9122**, or the loopback port chosen with `--passkey-port`. Do not forward to the LAN address or the health listener. They still accept only their original traffic. In token mode add `--allow-host dock.example --passkey-origin https://dock.example` and forward to the ordinary loopback listener instead (default 9121). Keep the proxy private and on the same machine. Never expose Docker controls to the public internet.

A proxy configuration for the LAN example, assuming TLS is already configured:

```nginx
location / {
    proxy_pass http://127.0.0.1:9122;
    proxy_set_header Host $http_host;
    proxy_buffering off;
}
```

Preserve the browser's Host (including a nondefault port), Origin and X-Hemodock. Don't manufacture these headers, rewrite paths, cache responses or log request bodies. The server checks the actual socket peer, not forwarding headers. The audit therefore records loopback for requests through the proxy and the LAN peer for setup ticket creation.

## First use

1. **LAN:** open the normal LAN dashboard and select **Set up a passkey**. Your browser carries a single-use ticket to the passkey address and removes it from the address bar. There is nothing to copy. If you arrived at the passkey address first, **Start setup** takes you back to the LAN page. A ticket lasts ten minutes; starting again replaces it. **Token:** open the passkey address and sign in with the existing server token. No ticket is needed.
2. Name the passkey and choose **Create passkey**. Complete the browser's verification prompt. You are signed in. If setup expires, start again on the original page. If the address cannot be reached, check the private network or VPN, name resolution, the certificate and the proxy target. Choose **Open anyway** if the browser blocked only the connection check.
3. Under **More → Passkeys**, check the key marked **In use now** and add a backup on another device. Verify with an existing passkey before creating the new one. You can rename or remove keys there, except the last key. Removal ends sessions using that key. The browser or password manager may retain its own copy.

The plain LAN page stays at operator level, including start, stop, restart and deploy when actions are enabled. **Sign in to edit** opens the passkey address. Use **Sign out** when done. Sessions expire after 12 hours or 30 minutes of inactivity; background refresh does not count. The extra LAN proxy listener rejects bearer credentials and webhooks.

In **token mode**, passkeys replace browser sign-in only. The server refuses to start with this option if any named account exists, even a disabled one. Omit the option to keep account sign-in. The server token still works for API calls, as do administrator-owned API keys with their original roles, and Git webhooks still require their signatures. All requests need the configured Host. Protect the server token even after enrollment: it still has administrator API access.

## Recovery and storage

Use the same state directory as the server. `hemodock --state DIR passkey list` shows names and IDs. `hemodock --state DIR passkey remove ID` removes one. If every key is lost, `hemodock --state DIR passkey reset` removes all keys and reopens web enrollment without restarting. Restrict access before recovery and enroll promptly.

Back up `conf/passkeys.json` with the private state directory. It contains public keys, labels, credential IDs, revisions, origin and counters, not authenticator private keys. A damaged store blocks setup and sign-in; restore a known good backup rather than treating it as empty. Setup ticket hashes, challenges and sessions stay in memory and disappear on restart. The browser must support discoverable, user-verified credentials and exporting the public key. ES256 and RS256 are supported, with no attestation requested.
