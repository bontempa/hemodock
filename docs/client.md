# Browser client

`client/` and `passkey_ui/` are the HemoDock browser packages, pinned to Blood 0.0.28. Run `bash scripts/prepare-client` after fetching the native package dependencies and before `blood check`, `blood test` or `blood build hemodock.main` in the repository root. The preparation step builds `out/client-v1.wasm` and `out/passkey-ui-v1.wasm` and writes the ignored `client_asset.blood` used by the native linker. CI runs the same preparation on both native targets. The release archive still contains only `hemodock` and `LICENSE`; neither the checkout nor Python, Node, or a WASM sidecar is needed at runtime.

The full app shell loads `./client-v1.wasm` once per document with a same-origin, no-redirect GET. The browser must receive `application/wasm` and an import-free module. The app document grants CSP `wasm-unsafe-eval`, without allowing general `unsafe-eval` or foreign scripts. The LAN health-only listener does not serve the client asset. The asset response itself does not grant `wasm-unsafe-eval`. A rewriter exposing the shell under a nested directory must preserve the relative asset URL; existing API URLs remain origin-rooted. Loading or running this module does not confer API access.

## ABI v1

`client_host.blood` supplies byte buffers and a synchronous `DockClient.run(opcode, value)` adapter after startup. The module exports `memory`, the pinned Blood allocator functions and `hd_client_v1(op, input_ptr, input_len, output_ptr, output_len) -> u64`. Lengths are bytes. Requests and replies are UTF-8 JSON. Zero means rejection (unknown opcode or malformed payload); a size larger than the provided output buffer means nothing was copied and the host retries in a larger buffer. The host bounds each buffer to 64 MiB and releases replaced allocations. The commands are pure; retrying them does not apply a transition twice.

| Opcode | Request | Reply |
| --- | --- | --- |
| 1 — refine | Scope, query, cached row projections, ordered server keys or optional server history timestamps | Indexes into cached rows, then appended server history rows; preserves local ordering for containers and stable server rank elsewhere |
| 2 — timeline | Timestamps in concatenated action/observation order | Stable newest-first row indexes |
| 3 — logs | Canonicalized text rows, stream, literal filter, independent find string | Filter occurrence count, visible row indexes and `[start,end)` highlight pairs measured in UTF-16 units |
| 4 — totals | Sample series and divisor | Newest-aligned aggregate series |
| 5 — plot | Sample series and large/small flag | Coordinates in the SVG view box, including the single-sample baseline |
| 10–19 — VT and live logs | Terminal initialization, input bytes (opcodes 11 and 16 accept base64 `data` strings; legacy decimal `bytes` arrays remain accepted), geometry, key events, write queue, streamed records, retention, selection or rate samples | Projected terminal state, outbound bytes, framed records, retained or selected rows, or process rates |
| 50 — identity | Sign-in, sign-out or server selection with current identity | Updated identity, session generation and job revision |
| 51 — response disposition | Request generation, response status/parse facts and whether an overview was loaded | Accept, discard, report a transport/HTTP error or clear the session |
| 52 — request plan | API path and selected server | Effective path, projection-header eligibility and timeout |
| 53 — refresh | Overview, inventory or job trigger/completion with visibility and in-flight state | Run now or keep a pending refresh |
| 54 — inventory | Current view, navigation order and inventory scope | Ordered inventory reads |
| 55 — connection | Connection, error and cached-overview facts | Status label, stale flag, last-update visibility and redraw |
| 56 — cadence | Empty object | Overview, job and log timer intervals in milliseconds |
| 57 — log refresh | Automatic/manual trigger with drawer, page, pause and selection facts | Whether to request new log rows |
| 58 — overview controls | Session/capability flags and latest job facts | Logout/read-only visibility and whether to show the job |
| 59 — log reply | Drawer/selection state and request generation | Ignore a stale reply, preserve current logs, or replace them |
| 60 — history days | Browser-local day labels in displayed order | Day headers interleaved with row indexes |
| 61 — history comparison | Action and optional localized before/after readings | Comparison caption or no caption |
| 62 — chart read | Chart metadata, current index and render/key/pointer/clear input | Labels, sample index, timestamp, marker position and slider state |
| 64 — inspector logs | Stream, filter, Find and canonical log window | Filtered rows, UTF-16 highlights, stream/severity decorations and count/empty state |
| 65 — inspector Find | Current/retained match, count, reset or step | Selected match, ordinal, disabled state and reveal intent |
| 66 — inspector scroll | Follow/scroll/reveal input and measured geometry | Pause, scroll and refresh intent |
| 67 — inspector export | Selected container and visible original rows | Filename and exact text shared by clipboard and file download |
| 68 — inspector shortcuts | Keyboard, modifier, drawer, Find and composition facts | Open, close, navigate or leave the event alone |
| 172 — action review | Action, target, availability, session, selection and ordered member identities | Button choices, confirmation text and review binding, or dispatch intent |
| 173 — job lifecycle | Local job metadata, submitted/replied job, generation and UI capability facts | Admission, dismissal and revision transitions, control states, accepted/rejected reply and tray presentation |
| 174–178 — local workflow | Search scope/query, age, log text, live refresh or shortcut facts | Search delay, relative age, canonical log line/severity, refresh delay or shortcut effect |
| 179 — state presentation | Container state and optional health/label override | Selected state, capitalized label and dot tone |
| 180 — metric presentation | Metric kind (`size`, `cpu`, `memory`) and optional numeric reading | Missing flag, normalized value, unit suffix and fractional-digit bounds for host locale formatting |
| 181 — visible attention | Connection mode and live/engine attention index lists | Selected attention index list |
| 182 — running status | Container state and Docker status text | Cleaned running-uptime label or dash |
| 183 — image order | Image byte sizes in loaded order | Stable descending-size image indexes |

Host responsibilities are startup, DOM/event/clipboard/stream capabilities, serialization of data already loaded, locale formatting, and matching JavaScript's existing Unicode case conversion before text enters Blood. Returned indexes address the exact snapshot submitted, not an updated list. Search still uses the existing optional server-ranked result with the original identity and stale-response guards. Local refinement, log filtering/find, the timeline merge and metrics do not add API calls.

## Extending it

Add typed requests and responses in a module under `client/` and reserve a new opcode in the same dispatcher. Keep the native API and DOM adapters separate. Pure editor conversion/diff and section projections can use the current retry contract; keep unsaved input in the browser. VT or any stateful editor/section transition must not use blind replay on a short output buffer: add explicit handles and a read-output operation, or use a pure state-in/state-out projection. Free or invalidate handles on drawer close, account/server change, or replacement of the underlying container. VT host code should own streams, geometry, keyboard events and actual sending, not VT parsing or sequencing. Streamed terminal and log chunks pass the SSE base64 `data` directly to opcodes 11 and 16; those opcodes keep the earlier decimal `bytes` field for compatibility. If the wire contract changes incompatibly, version both the exported function and asset path together.

The full-app host owns the actual HTTP requests, browser timers, visibility and DOM effects; it does not treat a lost connection as a sign-out. The passkey gate uses the same-origin native Blood projection on `GET /passkey/status?browser=1` to choose its screen. The setup-ticket flag is presence only; the ticket itself still travels only through the existing WebAuthn setup flow. The status contract without `browser=1` is unchanged.

`ui_terminal.blood` still adapts the terminal and live-log DOM, streams, timers and browser input; opcodes 10–19 and 176–177 own the projections. Current follow-up work: `ui_files.blood` conversion/editor/diff/dirty state; section actions, forms and list policy. In `script.blood`, `records` formats local dates through `Date` and renders the projected day headers; `comparison` localizes the reading inputs; `metric` measures the pointer geometry, formats readings, and updates the SVG/ARIA DOM. `selectedLogs`, `updateLogHit`, `scrollLogs`, and `drawLogs` adapt browser ranges, DOM node identity, geometry and text rendering; the clipboard, Blob/download URL, focus and timer effects stay in the browser. The history row action/status rendering in `record`, container sorting in `order`/`records`, stack column placement in `stacks`, link inference in `ports`, and app-health presentation in `appStatus` use the Blood projections while their DOM adapters remain JavaScript; state/health label and tone (179), metric units/precision (180), visible attention (181), running-status cleanup (182) and image ordering (183) are Blood projections, with locale formatting, DOM classes and index application left to the host. `ui_users.blood` still adapts the named-account credential form and pending proof calls; `ui_passkey.blood` retains WebAuthn calls and codecs, trusted input coalescing, form rendering and browser navigation. Keep the independent browser fixtures and exercise the dispatch from the packaged executable when moving further decisions.

The passkey page embeds the small, import-free `passkey_ui/` module without an asset request. Its scalar `hd_passkey_ui_v1` export chooses presentation and browser effects for credential prompts, pending results, key controls and trusted activity; only boolean/count facts and elapsed milliseconds cross that scalar interface. Its byte-buffer `hd_passkey_device_v1` export chooses the device-name default from browser user-agent/platform/touch facts. Those calls stay synchronous, and credential material and setup tickets stay in the existing browser/server transport. The module does not authorize sign-in or key mutations.

Run `blood test --engine vm` in `client/` and `passkey_ui/`, `node tests/telemetry.cjs out/client-v1.wasm`, and the release browser fixtures with the newly built executable (standalone search in `tests/integrations.py`; nested shell logs, chart input and offline history in `tests/logs.cjs`; standalone passkeys in `tests/passkey.py` and `tests/passkey.cjs`).
