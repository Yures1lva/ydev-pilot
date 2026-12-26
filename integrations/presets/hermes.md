# Hermes Agent preset

There are two independent connections. Use the plugin to give Hermes Ydev Pilot tools, or use the
`hermes` profile to make a Hermes model Ydev Pilot's brain. They can be used together.

## Give Hermes the Ydev Pilot tools (plugin)

1. Install Ydev Pilot on the same machine:

   ```sh
   uv tool install "localdive[all] @ git+https://github.com/EschatiaLabs/localdive"
   ydev-pilot setup
   ```

2. Install the plugin. From a clone of this repository:

   ```sh
   cp -r integrations/hermes ~/.hermes/plugins/ydev-pilot
   hermes plugins enable Ydev Pilot
   ```

3. Check that Hermes lists the plugin as enabled:

   ```sh
   hermes plugins list
   ```

4. Ask Hermes to take a screenshot or click something. It calls
   `mcp__ydev_pilot__screenshot`, `mcp__ydev_pilot__click` and the other tools.

## Give Hermes the Ydev Pilot tools (MCP)

If you prefer the MCP server instead of the plugin:

```sh
hermes mcp add ydev-pilot --command uvx --args --from "localdive @ git+https://github.com/EschatiaLabs/localdive" ydev-pilot mcp
hermes mcp list
```

## Use a Hermes model as Ydev Pilot's brain

The `hermes` profile uses a Nous Research Hermes model as the brain.

```sh
ydev-pilot models list
ydev-pilot models pull hermes
ydev-pilot doctor
ydev-pilot do "open the download page and scroll to the summary" --profile hermes
```

`ydev-pilot models list` prints the exact model tags for this machine and profile before anything is
downloaded.
