# Claude Code

Add Ydev Pilot as a user-scope MCP server:

```sh
claude mcp add --transport stdio --scope user ydev-pilot -- uvx --from "localdive @ git+https://github.com/EschatiaLabs/localdive" ydev-pilot mcp
```

With Ydev Pilot installed on PATH using either source command below, use the installed form:

```sh
uv tool install "localdive[all] @ git+https://github.com/EschatiaLabs/localdive"
pipx install "ydev-pilot[all] @ git+https://github.com/EschatiaLabs/localdive"
```

```sh
claude mcp add --transport stdio --scope user ydev-pilot -- ydev-pilot mcp
```

Without `--scope` the entry is local to the current project and stored in `~/.claude.json`. With
`--scope project`, Claude Code writes `.mcp.json` at the project root so the team shares it.
Remove the entry with `claude mcp remove ydev-pilot --scope user`. List configured servers with
`claude mcp list`.

Docs: https://code.claude.com/docs/en/mcp
