# MCP server

Ydev Pilot runs a local [Model Context Protocol](https://modelcontextprotocol.io/) server. Other agents can use its screen, input and voice tools on the same machine. Stdio is the default transport.

## Claude Desktop and ChatGPT

`ydev-pilot bridge` is the server for these two. It does nothing itself: it hands every call to the Ydev Pilot that is open, so the arrows, cards, safety rules and the stop key are the same as for your own requests. If Ydev Pilot is closed, it opens it in a Terminal window. On the Mac, this creates the extension for Claude Desktop, and with `--chatgpt` it also adds the server to `~/.codex/config.toml`, after a copy of that file:

```sh
.venv/bin/python scripts/ligar_apps.py
```

- Each assistant is let in once with a card, until Ydev Pilot closes.
- It sees one window at a time, after a card for each program. It never gets the whole screen, the microphone or the values of fields.
- Its tools are `status`, `look`, `open`, `click`, `type_text`, `press_keys`, `scroll`, `drag`, `point`, `choose_file` and `do_steps`, which does up to 40 steps in one call. Claude or ChatGPT decides: these tools use no model of Ydev Pilot. Risky actions still ask.
- Only one request runs at a time. It never interrupts yours, and yours ends it.
- When a step fails, `cause` and `state` say what was in the way and what was left behind. `expect` names the person or group a message is for. See [working in one window](window-control.md).
- `status` tells in `waiting_for` whether Ydev Pilot waits for a card, for Resume, for the mouse to rest or for a permission of macOS. When it is empty and a call still hangs, the question comes from Claude or ChatGPT itself. Ydev Pilot cannot see that one.
- While they work, the bar stays an icon with a caption, so that it does not lie on the window. It opens for a click, and for whoever types or points there.
- The names on the cards come from the program that connects, so they tell who says it is asking, not a proof.

The rest of this page is about `ydev-pilot mcp`, which works without an open Ydev Pilot.

## Start the server

To run the Ydev Pilot release pinned by the npm package, use `npx`. You need Node.js 18 or newer and either `uv` or `pipx` on `PATH`.

```sh
npx -y localdive mcp
```

The `uvx` command runs Ydev Pilot from the repository's `main` branch.

```sh
uvx --from "localdive @ git+https://github.com/EschatiaLabs/localdive" ydev-pilot mcp
```

If Ydev Pilot is already on your `PATH`, you can run that installed version directly.

```sh
ydev-pilot mcp
```

Prepare the models and permissions on the same machine first:

```sh
ydev-pilot setup
ydev-pilot setup --yes
ydev-pilot doctor
```

## Tools

| Tool | Arguments | Result |
|---|---|---|
| `screenshot` | `monitor=None` (1 or higher when set), `max_side=1280` | PNG from the specified monitor, the configured monitor, or the monitor under the pointer, in that order. Also returns width, height and monitor. |
| `controls` | None | `app`, `window`, `source` and `note` of the front window, and `controls`: each control's `id`, `role`, `name`, `state` and `box`, without field values. An empty list with a `note` means the window shows no controls to other programs, so use `screenshot` |
| `locate` | `target` | Coordinates, found state, optional box and note |
| `click` | `target=None`, `x=None`, `y=None`, `button="left"`, `double=False` | Click by description or global coordinates |
| `type_text` | `text`, `target=None`, `enter=False` | Type into focus or a target |
| `press_keys` | `keys` | Press a list of key names together |
| `scroll` | `direction`, `amount=5`, `target=None` | Scroll up, down, left or right |
| `open` | `what` | Open an app, URL or path |
| `point` | `target`, `note=""` | Requires the overlay. The standalone `ydev-pilot mcp` server draws nothing. Run `ydev-pilot point "<target>"` in a terminal. |
| `say` | `text` | Speak through the attached local voice |
| `listen` | `seconds=8` | Record and transcribe the microphone |
| `run_task` | `goal`, `mode="do"`, `max_steps` (defaults to configured `max_steps`), `max_seconds` (defaults to configured `max_seconds`, `0` for no time limit), `max_actions` (defaults to configured `max_actions`, `0` for no limit), `app` (optional) | Run the decision loop; modes are `do`, `show` and `auto`. With `app`, every step stays in the windows of that app |
| `status` | None | `ok` (bool), `version` (str), `profile` (str or null), `stopped` (bool), `overlay` (bool), `voice` (bool) |
| `last_run` | None | `log`: the last run as `ydev-pilot logs` prints it, without typed text and API keys. The request and the names on the screen are in it. An empty `log` with a `note` means nothing has been run yet |

Give `click` either a target or both coordinates. Use `mode="show"` to remove input actions from the decision options. Use `mode="auto"` to make one routing decision among `act`, `show`, `answer` and `ask` before Ydev Pilot follows that route.

## Client configuration

Claude Desktop, Cursor, LM Studio and similar clients use this JSON shape:

```json
{
  "mcpServers": {
    "ydev-pilot": {
      "command": "uvx",
      "args": ["--from", "Ydev Pilot @ git+https://github.com/EschatiaLabs/localdive", "ydev-pilot", "mcp"]
    }
  }
}
```

OpenCode takes one command array:

```json
{
  "mcp": {
    "servers": {
      "ydev-pilot": {
        "type": "local",
        "command": ["uvx", "--from", "Ydev Pilot @ git+https://github.com/EschatiaLabs/localdive", "ydev-pilot", "mcp"]
      }
    }
  }
}
```

Ready-to-paste files and client-specific locations are indexed in [docs/integrations](integrations/README.md). For Hermes there is also a [plugin](hermes.md) that does this.

## Risk confirmation

Risky actions use the overlay when it is attached. Without an overlay, the server asks through MCP elicitation when the client supports it. If neither confirmation path is available, the action is refused.

`--allow-risky` removes this refusal and elicitation boundary for actions accepted by the policy:

```sh
ydev-pilot mcp --allow-risky
```

Use it only for a client and task you trust. The safety policy still evaluates actions and dry-run behavior still applies.

## Loopback HTTP

Stdio is recommended for local clients. For a client that needs streamable HTTP, bind an explicit loopback address and port:

```sh
ydev-pilot mcp --http 127.0.0.1:8765
```

The server rejects wildcard and non-loopback addresses. Keep the endpoint on your machine.

## Data boundary

Ydev Pilot executes tools and runs its configured models locally. The MCP client receives tool arguments and results, including screenshots and transcripts when those tools are called. A hosted client can send that content to its provider. Review the client's data policy before granting screen or microphone access.

Ydev Pilot itself has no telemetry, hosted relay or account requirement.
