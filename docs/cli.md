# Command line

Run `ydev-pilot --help` for the installed command set. Append `--help` to a command for its options.

## Desktop session

```sh
ydev-pilot up
```

`ydev-pilot` with no command also starts the desktop session.

| Option | Meaning |
|---|---|
| `--headless` | Skip Qt and write duplex events as JSON lines |
| `--listen always` | Keep the microphone open and segment speech with VAD |
| `--listen push_to_talk` | Transcribe only while the configured talk key is held |
| `--listen off` | Disable microphone input |
| `--voice` | Speak reply text when the voice runtime is available |
| `--no-voice` | Keep reply text and disable speech output and microphone input (unless `--listen` is given) |

`--listen` and the voice flags override the current configuration for that process. `--no-voice` without `--listen` needs no speech models. The default listen mode is `always`. Reply voice starts automatically only when the voice extra and cached TTS model are available.

Headless example:

```sh
ydev-pilot up --headless --listen always --no-voice
```

Each output line is a JSON object with `type`, `data` and monotonic `ts` fields. See the [duplex event contract](duplex.md#event-contract).

Only one desktop or headless session runs for the current user. Running `ydev-pilot up` again brings the existing desktop bar forward and exits. Stop the running session with:

```sh
ydev-pilot stop
```

## Start at login

```sh
ydev-pilot autostart enable
ydev-pilot autostart status
ydev-pilot autostart disable
```

The login item runs `ydev-pilot up` for the current user. Ydev Pilot writes a LaunchAgent under `~/Library/LaunchAgents` on macOS, an HKCU Run value on Windows, or an XDG desktop entry under `~/.config/autostart` on Linux. These commands do not require administrator privileges.

## One request

Route one request through the decision model:

```sh
ydev-pilot run "What is open?"
```

Run a desktop task directly:

```sh
ydev-pilot do "Open the calculator"
```

Add `--show` to point and explain without sending mouse or keyboard input. Add `--dry-run` to preview an action plan. Risky actions still require confirmation unless `--yolo` is supplied.

Add `--verbose` to see every decision with its other choices, how a control was found, and the seconds per model call:

```sh
ydev-pilot do "Click the Back button" --verbose
```

Point at one target:

```sh
ydev-pilot point "the Send button"
```

### When something fails

A failed command prints what happened, why, and what you can do. The exit code tells a script the same:

| Code | Meaning |
|---|---|
| `0` | Done |
| `1` | Another error. The text names it |
| `2` | The command line is wrong |
| `3` | The target was not found on the screen |
| `4` | Ydev Pilot acted and could not confirm the result |
| `5` | A question needs your answer and nobody could be asked |
| `6` | You said no |
| `7` | A model or the model server did not answer |
| `8` | The step limit, the time limit (`max_seconds`) or the action limit (`max_actions`) was reached |
| `130` | You stopped it |

Ydev Pilot keeps the last run, whatever started it: the command line, the bar, an MCP client or Hermes. Print it for a bug report:

```sh
ydev-pilot logs
ydev-pilot logs --redact
```

An MCP client gets the same log from the `last_run` tool.

Text that Ydev Pilot typed is left out. `--redact` also replaces home paths, UNC shares and your OS username. Your request and the names on the screen are still in it, so read it before you share it.

To see how long each stage of the last tasks took, run `ydev-pilot report`. Add `--json` for the numbers as JSON. See [latency ledger](latency.md).

## Past tasks

```sh
ydev-pilot history
ydev-pilot history clear
ydev-pilot diagnostics
ydev-pilot diagnostics --export steps.json
ydev-pilot diagnostics --clear
```

These print and delete what Ydev Pilot keeps while `task_history` is on. See [task history](safety.md#task-history). `diagnostics` shows how the steps of Claude and ChatGPT ended. See [diagnostics](window-control.md#diagnostics).

## Setup and diagnostics

| Command | What it does |
|---|---|
| `ydev-pilot setup` | Names the profile for this computer and the missing models. Changes nothing |
| `ydev-pilot setup --yes` | Downloads the missing models, saves the profile and runs the doctor. With `listen.wake_word` set it also downloads the speech models |
| `ydev-pilot models list` | Lists the profiles and the models on your servers |
| `ydev-pilot models pull balanced` | Downloads, selects and checks one profile |
| `ydev-pilot models pull voice` | Downloads the speech models |
| `ydev-pilot doctor` | Uses every part once and says what works |
| `ydev-pilot doctor --quick` | The same without asking the models |
| `ydev-pilot doctor --models-only` | Checks the configured models without interacting with the desktop |
| `ydev-pilot doctor --ping` | Sends one tiny request to each configured provider. Warns first, and can incur charges |
| `ydev-pilot doctor --json` | Prints the whole report as JSON for scripts and AI agents. Never contains key values |
| `ydev-pilot doctor --voice` | Checks speech models, audio devices and the echo cancellation setting without recording |
| `ydev-pilot doctor --audio-latency` | Includes the voice checks and records 50 ms of microphone input to measure latency |
| `ydev-pilot config show` | Prints the settings in use |

`setup --yes`, `models pull` and `doctor` end with exit code `1` when something needs a fix. See [troubleshooting](troubleshooting.md) for every line of the doctor.

## MCP server

```sh
ydev-pilot mcp
```

The default transport is stdio. The optional HTTP transport accepts a loopback address only. See [MCP](mcp.md) for client examples and risky-action behavior.
