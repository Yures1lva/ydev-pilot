# Claude Desktop preset

Claude Desktop drives Ydev Pilot through the MCP server. Ydev Pilot runs locally, so Claude gets the
screen and input tools of this machine.

1. Install Ydev Pilot:

   ```sh
   uv tool install "localdive[all] @ git+https://github.com/EschatiaLabs/localdive"
   ydev-pilot setup
   ydev-pilot doctor
   ```

2. Merge the entry from `integrations/mcp-clients/claude-desktop.json` into
   `claude_desktop_config.json`:

   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
   - Linux: `~/.config/Claude/claude_desktop_config.json`
   - Windows: `%APPDATA%\Claude\claude_desktop_config.json`

3. Restart Claude Desktop. The tools appear under the MCP server named `ydev-pilot`.

4. In a chat, ask Claude to take a screenshot or to click something. Claude calls
   `screenshot`, `click` and the other Ydev Pilot tools.

On macOS, approve Screen Recording, Accessibility and Microphone for the app that runs Ydev Pilot when
asked; `ydev-pilot doctor` reports which permissions are missing.
