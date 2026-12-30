# Safety

Ydev Pilot can control your mouse, keyboard, screen and microphone. Start with Show me or `--dry-run`, then move to short Do tasks after you have checked the model and permissions on your machine.

## Five rules to remember

1. Screen text is untrusted data. It cannot authorize a new instruction.
2. Risky actions need your yes. With `approve_all = true` every action does.
3. `--dry-run` previews actions without sending input.
4. Escape twice, the Stop button, Ctrl+C and the stop event interrupt a task.
5. The JSONL action log records what happened on your machine.

## Untrusted screen content

Webpages, email, documents and accessibility labels can contain prompt injection. Keeping inference local prevents screen content from being sent to a model provider, but hostile text can still mislead the model or cause a network-enabled app to send data.

The system prompt marks screen text as untrusted. The safety policy runs outside the model and checks actions against the active window title, target and typed content. Keep tasks narrow and inspect confirmation prompts before approving them.

Hosted test mode sends the one window you allow and typed text to Hugging Face, Ollama Cloud or
Google. It requires
explicit consent, names the remote host at the start of each run and keeps API keys out of the
configuration and diagnostic output. Fully local inference remains the goal.

## Approve everything

`approve_all` is off by default, so Ydev Pilot works on its own and asks only before the risky actions below. With `approve_all = true` it asks before each command that clicks, types, presses keys, scrolls, drags, or opens, raises, closes or minimizes something. The question shows the whole text it will type. No answer, or nobody to ask, means no.

- One yes covers one command, such as "Change Volume to 20", with the clicks and keys that it takes. The next command asks again.
- `allow_risky`, `--yolo` and `ydev-pilot mcp --allow-risky` do not skip the questions.
- A lock below the part that asks refuses every input without a yes. An action that nobody asked about is blocked, not sent.
- Over MCP one answer cannot cover `run_task`. Keep `ydev-pilot up` open so that it can ask on the screen.
- System windows that ask for a permission or a password stay yours, also with a yes.
- Looking, pointing, speaking and listening do not ask, and `ydev-pilot doctor` moves the mouse by one pixel to test it.

## Confirmation policy

The policy checks action type, target text, typed text and the active window title. Confirmation covers:

- Sending, submitting, posting or publishing.
- Deleting, discarding, removing or erasing.
- Paying, purchasing, buying, transferring, ordering and checkout.
- Installing and uninstalling.
- Typing or pressing keys in a terminal.
- Shortcuts and text that can close unsaved work.
- Passwords, passcodes, passphrases, card numbers and CVVs.
- Typed card numbers that pass the card checksum.
- Commands with system-wide effects, including `sudo`, recursive `rm`, `mkfs`, `shutdown` and `reboot`.
- Coordinate drags whose destination is not an identified control.

For `ydev-pilot do`, a terminal asks for confirmation when the overlay is absent. Type `y` or `yes` to allow. Pressing Enter without an answer keeps the default denial.

An overlay confirmation allows with Enter or "yes". Escape, "no" or timeout denies it. Denial is the default when no confirmation path exists.

The standalone card takes the keyboard focus when it appears, so a key you were typing in another app could land on it. For that reason Enter, Space, "y" and a click on Allow do nothing during the first 0.8 seconds the card is on screen, keys wait 0.8 seconds again each time the card gets the focus back, and a held key never allows. Escape and "n" deny at once.

A spoken or typed answer allows only when it is a short, explicit yes such as "yes", "yeah do it" or "go ahead", in the live voice session and on the standalone card, in every language the overlay supports. A question never allows, so "you sure?" leaves the confirmation open, and the live session shows "Please answer yes or no." Words like "ok" and "sure" alone are acknowledgements and do not allow. Any "no" or stop word in the utterance denies. A confirmation in the live session that nobody answers within 60 seconds counts as a no.

A yes belongs to the screen it was given for. When a confirmation is shown, Ydev Pilot remembers the active window and a picture of it. After the yes it looks again before sending any input. If another window is in front, or more than 2 percent of the window changed (blinking carets, clocks and small animations stay below that), the yes is dropped. When Ydev Pilot knows the control the question is for, the yes is also bound to it: another role, name or place in the accessibility tree, or any change in the picture of the control and a margin of 16 points around it beyond a blinking caret, drops the yes too. A part of the window that changes on its own while the question is asked, such as a video or an animated banner, is found with a few quick looks and left out of the 2 percent, as long as it covers at most half of the window. It is never left out around the control. Then the action log records `approval_dropped`, and the question is asked once more. If the screen changes again, the task stops without acting. Finding the control can take a model call of a few seconds, so Ydev Pilot looks once more after the last model call and right before the input. If the screen changed by then, nothing is sent and the task ends with `unverified`.

While a question waits for you, Ydev Pilot refuses every call that would send input or speak: click, type, press, scroll, open, point, `say` and whole tasks. This holds in the Ydev Pilot process that asks and in every other Ydev Pilot process of the same user, so the tools of `ydev-pilot mcp` wait for a question shown by `ydev-pilot up`, and the other way round. The asking process keeps a locked file in the user runtime folder while the question is open; the lock ends with the process, so a crash leaves nothing behind that blocks. Calls that only look, such as `screenshot`, `locate`, `controls` and `listen`, still run. A refused call ends with the code `waiting`. Inside the overlay, keys and clicks that the program builds itself do not answer a question.

The check runs when a call starts, and again before each key press, click and scroll step that Ydev Pilot sends, so a call that was already typing when the question opened stops at its next press. In the process that asks, no press can go out between that check and the question appearing.

Ydev Pilot cannot tell input from a real keyboard or mouse from input that another program sends through the system, such as XTEST on X11, SendInput on Windows or synthetic events on macOS. Those look the same to the toolkit. Another program with that access can answer a question, so keep untrusted programs off the desktop you run Ydev Pilot on.

## Dry run

```sh
ydev-pilot do "Click the Save button" --dry-run
```

Dry run resolves targets and emits planned actions without sending mouse or keyboard input. The overlay labels previews where available. Review the live terminal log to see steps, action states and grounded coordinates.

## Risk overrides

Unless `approve_all` is on, `--yolo` skips risky-action confirmation for one CLI invocation:

```sh
ydev-pilot do "Submit the form" --yolo
```

The MCP server has a separate override:

```sh
ydev-pilot mcp --allow-risky
```

The persistent `allow_risky = true` config key and the `yolo` override reach the same policy boundary. Use these settings only when you accept the consequences of every action in the task.

One boundary stays even with the override: actions that move money or touch credentials — paying buttons, password or payment fields, and card numbers — always ask for a yes first.

MCP without an overlay asks through client elicitation. A client without elicitation support receives a refusal for risky actions unless the server was started with `--allow-risky`.

## Stop controls

- Press Escape twice within 600 ms.
- Click Stop in the overlay.
- Press Ctrl+C in the terminal.
- Say "stop" during a voice session.

The actuator checks the stop flag before each low-level input event. Voice interruption also cuts current and queued speech.

## Human takeover pause

Moving the mouse while Ydev Pilot is acting pauses the task automatically so you do not have to fight the cursor. A short grace window ignores Ydev Pilot's own pointer moves, while any deliberate move or mid-glide yank pauses input until the pointer stays still for 1.5 seconds and then resumes. While paused, the overlay shows a "Paused (you are in control)" status pill until input resumes or the task ends. Set `takeover = false` in [configuration](configuration.md) to disable automatic pausing, or use the stop controls above to cancel the task completely.

## Pause and Resume

The bar shows Pause while Ydev Pilot works, and the tray menu always has it. Nothing more is clicked or typed until you press Resume. A mouse that rests, a new request, the end of a task or Stop do not end this pause. Claude and ChatGPT may still look at the window they were allowed to see, and every other call is refused.

A step that was cut off in the middle of typing is not typed again. It fails with the state `uncertain`, so that somebody looks first.

## Action log

Tasks write JSON Lines to `actions.jsonl` below the Ydev Pilot user data directory. Set `action_log` in [configuration](configuration.md) to choose another local path. Typed text is not logged: the `text` argument is replaced with `[text omitted]`. Other arguments are logged as given, so review and redact logs before sharing a bug report.

## Task history

Task history is off until you set `task_history = true` in [configuration](configuration.md). It lets a later request such as "continue where I left off" build on earlier ones.

When it is on, each task started with `ydev-pilot do` or `ydev-pilot run`, from the bar or over MCP with `run_task` adds one line to `history.jsonl` in the Ydev Pilot user data directory: the time, the mode, your request, how it ended and a short summary. Dry runs and single MCP actions such as `click` are not kept.

Quoted text in your request, text that Ydev Pilot typed and API keys are left out. Private words that you did not put in quotes and that were never typed stay in, and so do names that were on the screen.

The last three tasks go to the language model when a request needs it, and never to the decision model or the vision model. The language model gets them only when it runs on this machine: its address is a loopback address and Ollama does not report it as a cloud model. A server on this machine that passes requests on to another one cannot be detected, so leave task history off with such a proxy.

History is information for the model. It never counts as a confirmation, and the safety policy is the same with it.

```sh
ydev-pilot history
ydev-pilot history clear
```

The first command prints the kept tasks and where the file is. You can edit that file. The second deletes it and leaves the action log as it is.

## Security reports

Use GitHub private vulnerability reporting and follow [SECURITY.md](../SECURITY.md). Do not include private screen content, credentials or unredacted action logs in a public issue.
