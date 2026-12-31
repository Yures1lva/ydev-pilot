# Working in one window

This page is about the steps that Claude and ChatGPT do through [the bridge](mcp.md): what gets in their way, how that is told, and what is known to work.

## Causes

A failed step has a `cause`. Only what was observed gets a name.

| `cause` | Meaning | What helps |
|---|---|---|
| `window_covered` | A window of another program, or the bar of Ydev Pilot, lies on the control or on the place. | Ydev Pilot waits 0.5, 1, 2 and 4 seconds by itself. Then move that window. |
| `dialog_open` | The program has opened a dialog that was not looked at yet. | `look` shows the dialog. |
| `menu_open` | A menu or a drop-down list of the program is open, and the control is not in it. | Choose an entry, or press `esc`. |
| `focus_changed` | Another program took the keyboard. | Look, then decide what is missing. |
| `pointer_moved` | The mouse or keyboard was used during the step, by a person or another program. | Wait until it rests. |
| `paused_by_person` | Somebody pressed Pause. | Only Resume in Ydev Pilot ends it. |
| `keyboard_layout` | The layout in use has no such key. | Use a menu, a button or the command palette. |
| `pilot_approval` | Ydev Pilot needs a yes, and nobody could be asked. | Answer the card. |
| `system_permission` | macOS does not allow it. | System Settings, Privacy & Security. |
| `target_changed` | The name in `expect` is not shown, or the text left the field before Enter. | Open the right conversation. |
| `draft_present` | The field of a messenger holds a text already. | Ask the person. |
| `effect_unconfirmed` | The step may or may not have worked. | Look. |
| `unknown` | Nothing shows why. | Look. |

On macOS the system tells which window would get the click. A layer that lets every click through, such as the frame that some assistants draw around the screen, is therefore not in the way.

The person reads the same in the timeline, in English or Portuguese. Details beside the end of a step opens it. The timeline is kept in memory only; its last line counts the steps that `ydev-pilot diagnostics` keeps for a week.

## States

| `state` | Meaning |
|---|---|
| `not_done` | Nothing went out. The step may be tried again when the cause is gone. |
| `partial` | The first half is done, such as a text without its Enter. |
| `uncertain` | Something went out, and its effect was not seen. |

After `partial` or `uncertain` the same step is refused until `look` was called. If it sends something, a card then asks the person. Ydev Pilot remembers such steps as keyed digests in memory, without their text, and forgets them when it closes.

`do_steps` ends at the first step that fails and tells `done` and `failed_step`. Continue there instead of sending the whole list again.

## Messages and files

- A new line in `type_text` is typed with Shift+Enter in a messenger or a mail program, where Enter would send the first line. Only `enter` or a Send button sends.
- `expect` looks for the name above or below the text field, in the title, and in the row of the Send button when it stands there alone. That is where WhatsApp shows the recipient below the preview of a file. An entry of the conversation list does not count.
- Forwarding a message always asks on a card, also in the auto mode, because WhatsApp does not tell a program who is marked in its list "Send to". The last Forward button, and Enter in that list, need the name as `expect`. Without it, without a yes, or when the list does tell that somebody else is marked, nothing is sent. The Forward entry of a menu only opens the list and does not ask.
- A control is only clicked when its name fits. When the named one is gone, the step ends with `not_found` and the names that are there.
- `choose_file` takes the whole path of one file. It waits up to 5 seconds for the window of macOS that asks for a file, goes to the path there, checks that it arrived whole and presses Open. It sends nothing. Mac only.
- To choose from a drop-down list of a web page, click the list by its name and then the entry by its name. The picture shows the open list, and menus of other programs are never in it. Mac only.
- After a menu or a dialog closed, `look` waits up to 1.5 seconds for what follows, such as a file dialog or a preview.

One list that attaches a file, with the names that WhatsApp uses in Portuguese:

```json
[
  {"do": "click", "target": "Compartilhar mídia", "expect": "Ana"},
  {"do": "click", "target": "Arquivo"},
  {"do": "choose_file", "path": "/Users/ana/Documents/plano.pdf"},
  {"do": "type_text", "target": "Campo da legenda", "text": "O plano", "expect": "Ana"},
  {"do": "click", "target": "Enviar", "expect": "Ana"}
]
```

## What each action needs

Tested means: with a drawn desktop in `tests/`, not with the real program. Nothing in this table was measured with the real VS Code or WhatsApp yet.

| Action | Mouse | Window in front | Tested |
|---|---|---|---|
| Look, status | No | No | Yes |
| Button of the Calculator, or of a program in `mouse_free_apps` | No | No | Yes |
| Button without risk under another window | No, when the program offers a handle | No | Yes |
| Other buttons, lists, tabs | Yes | Yes | Yes |
| A place by `x` and `y`, a drag | Yes | Yes | Yes |
| Text, Enter, shortcuts | No | Yes, checked before every character | Yes |
| Dialog to choose a file | Yes | Yes | Only that it is found, followed and left |
| Terminal, command palette | No | Yes | Only that the keys go to the right window |

## The miniature

While Ydev Pilot waits for a covered control, or presses a covered button by its handle, a corner of the screen shows the covered window small, with a ring around the control and the name of the program. A dashed ring means waiting. A full ring with a dot means that the button was pressed and the window changed.

The picture is blurred before it is drawn: about 8 points of the window become one dot, so normal text cannot be read, but very large text may be guessed. It is kept in memory only while it is shown and is not sent anywhere. Clicks go through it, and it stays away from the control, the bar and the mouse. Without a free corner it does not appear.

It shows only for steps that see one window alone, so on macOS for now, and was tried only with a drawn desktop. Set `miniature = false` in the configuration to turn it off, and start Ydev Pilot again.

## Diagnostics

Ydev Pilot keeps one line for each step of Claude and ChatGPT in `diagnostics.jsonl` in its user data directory, for 7 days and at most about 2,000 steps. A line has the day, the seconds since Ydev Pilot started, its version, the assistant, the tool, the program, a name for the window that means nothing after that run, the way it was done, `cause`, `state`, the program in front before and after, the program that covered the control, how far the mouse moved, the number of cards and the time it took.

It has no typed text, no title, no name of a control or conversation, no path and no picture. Nothing sends it anywhere. Read an export before you share it, because it names your programs.

```sh
ydev-pilot diagnostics
ydev-pilot diagnostics --export steps.json
ydev-pilot diagnostics --clear
```

Set `diagnostics = false` in the configuration to keep nothing.

`pointer_px` tells that the mouse moved, not who moved it. `cards` counts only the cards of Ydev Pilot: questions of Claude, ChatGPT or macOS are not seen here. If an assistant asks again and `cards` is 0, that question came from the assistant.

### Does a floating window get in the way

Do the same steps ten times in each setting, with test data, the same program, screen and keyboard layout. Export and clear between the settings.

1. No floating window.
2. The floating window beside the control.
3. The floating window on the control.
4. An ordinary window on the control.

Compare `causes`, `front_changed`, `pointer_px` and the seconds. Only a difference between 1 and 2 or 3 says something about the floating window. This was not measured yet.

## Programs made with Electron

VS Code and others made with Electron may show no buttons to other programs. Then only the picture is left to find a control. With this setting Ydev Pilot [asks them to show their controls](https://electronjs.org/docs/latest/tutorial/accessibility):

```toml
electron_apps = ["com.microsoft.VSCode"]
```

The program may then act as if a screen reader were there, until it closes. This was tried only with a drawn program, so try it with test files first.
