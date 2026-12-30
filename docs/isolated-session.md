# A session apart: evaluation

Some actions need the keyboard and the front, so a person and Ydev Pilot cannot do them at the same time on one desktop. This page compares the ways around that. It rests on documentation and reports read on 2026-12-29. Nothing here was built or measured.

## Decision

Do not build an isolated session now. Go on with actions that need no front window, and measure them with [diagnostics](window-control.md#diagnostics). If many steps of real work still end with `focus_changed`, `pointer_moved` or `window_covered`, try the VS Code extension first and a virtual machine second.

## Comparison

| Way | Works beside the person | What speaks against it |
|---|---|---|
| Accessibility actions, as today | Buttons that offer a handle | Not every control has one, and text still needs the front |
| Events sent to one process | Partly | Chrome [drops such clicks](https://cua.ai/blog/inside-macos-window-internals), and a program may ignore them when it is not in front |
| Private functions of macOS | Mostly, by the same report | Undocumented, can break with any update, and games and drawing programs still take the mouse |
| Extension for VS Code | Yes, inside VS Code | One program only, and one more thing to install and keep safe |
| Virtual machine with macOS | Yes, it has its own mouse and front | At most [two at a time](https://eclecticlight.co/2023/09/14/current-limitations-on-macos-virtual-machines-running-on-apple-silicon-macs/), no nested ones, most programs of the App Store do not run, and accounts must be set up again. That report is from 2023 |

A second user on the same Mac was not evaluated: no source was found that says whether its windows can be read and used while another user is in front.

## What it means for the two programs

- **VS Code** fits a virtual machine or an extension. The files of a test project can be copied.
- **WhatsApp** fits neither well. A second device would hold the conversations of the person, and that is a decision about privacy for them and not a technical detail.

## The extension, if it comes

It would offer three things and no more: list the folders of the workspace, open a terminal, and tell how an allowed command ended. VS Code reports the end of a command through [shell integration](https://code.visualstudio.com/docs/terminal/shell-integration), and the exit code can be missing, so a missing one has to count as unsure.

- It never takes a free command from outside. Each command is on a list that the person wrote.
- It listens on no network port. It uses a socket that only this user can open, with a secret for each session.
- It answers only for the workspace that the person allowed, and refuses one that VS Code does not trust.

## When to look again

- Ten repetitions of a scenario with test data, in the way of [this list](window-control.md#does-a-floating-window-get-in-the-way), show where steps stop.
- A new version of macOS changes what one program may do in another.
