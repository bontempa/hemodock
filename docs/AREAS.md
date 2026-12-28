# How features fit together

Each feature area owns two files: `AREA.blood` (server and command line) and `ui_AREA.blood` (page).
Shared files belong to the maintainer: `tasks`, `jobs`, `store`, `access`, `areas`, `http`, `routes`, `clients`,
`serve`, `main`, `history`, `script`, `style`, `page`, `ui_kit`, `package`.

## Rules

1. **The server loop never waits.** `route_AREA`, `tick_AREA` and `done_AREA` must return at once. A quick local Docker
   read through `engine(socket, path, log)` is fine for a request that names no server. Everything else (network, git, Compose,
   slow Docker calls, other servers) runs in a child: `want(mut s, TaskSpec { kind: "AREA", ... })`, finished in `done_AREA`.
2. **Changes are recorded actions.** Anything that changes Docker or a file a person cares about goes through
   `start_job(mut s, JobSpec { ... })`. That starts this binary with the same command a person could type. The command calls
   `begin_turn` before its first change and `end_turn` after, so history and crash recovery work for free.
3. **Check permission first.** Every route starts with `if gate(s, req, LEVEL) is .Some(no) { return no.clone() }`.
   `SEE` reads; `ACT` starts, stops and deploys what exists; `MANAGE` creates, edits, removes and configures;
   `CONSOLE` opens a shell; `ADMIN` manages people, servers and secrets.
4. **Secrets** go through `TaskSpec.env`, `TaskSpec.input` or `JobSpec.input`. Never in arguments, logs, history, error texts,
   API answers or page data. Say only whether one is set.
5. **Text from outside is hostile**: names, labels, logs, git output, registry answers. Validate before use, pass arguments as a list
   (never a shell string), put free text after `--` where the program supports it, use `clean()` for terminals, and `textContent` on the page.
6. **Settings** are JSON in `<state>/conf/NAME.json` through `conf_read` and `conf_write`. A read error is an error, never "empty".
7. **Other servers**: use `socket_for(s, req)` for the Docker socket and pass `server: req.server.clone()` to jobs. Refuse with 409 when a
   feature works only on this machine.
8. **Never delete data silently.** Removing a volume, image or file is always explicit, names what goes, and is confirmed on the page.

## Page

`HD.addView({id,title,path,render(root,parts),update(),leave()})` adds a screen under More. `HD.addTab({title,render(root,container),leave()})`
adds a tab to the container panel. `HD.hooks.containerAction` and `stackAction` take `{icon,title,when(x),run(x)}`. `HD.hooks.event` gets `(name,data)`.
Widgets: `HD.dialog`, `HD.confirm`, `HD.table`, `HD.head`, `HD.job`, `HD.stream`, `HD.toast`. `HD.api(path, body)` posts when there is a body.
`HD.can('act'|'manage'|'shell')` hides what is not allowed; the server decides. Dark theme and existing variables only. It must work at 390 px,
by keyboard and with a screen reader. No external resources: the page's security policy blocks them.

## Tests

`blood test` for pure logic in `AREA_tests.blood`. `tests/AREA.py PATH_TO_BINARY` for behaviour, using `tests/common.py`.
`tests/AREA.cjs PATH_TO_BINARY` for the page, using `tests/ui.cjs`. Real Docker tests use only objects named `hemodock-e2e-*`
and remove exactly those by name.
