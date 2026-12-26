# LM Studio preset

LM Studio serves local models over an OpenAI-compatible endpoint on `127.0.0.1:1234`.

1. In LM Studio, load a vision-capable model and start the local server. Keep the default port
   `1234`.

2. Let Ydev Pilot detect the server and write its config:

   ```sh
   ydev-pilot setup
   ```

3. List the profiles and their model tags:

   ```sh
   ydev-pilot models list
   ```

4. If the active profile points at another runtime, open the config and point its brain and eyes at
   the LM Studio endpoint:

   ```sh
   ydev-pilot config edit
   ```

5. Check the endpoint and permissions:

   ```sh
   ydev-pilot doctor
   ```

6. Run a task, or start the overlay:

   ```sh
   ydev-pilot do "open the report and scroll to the summary" --profile balanced
   ydev-pilot up
   ```

## Profiles for LM Studio

`lmstudio-tiny`, `lmstudio-balanced` and `lmstudio-max` use the memory tiers of the Ollama profiles
with models that LM Studio serves. `lmstudio-balanced` uses `qwen/qwen3.5-4b` as the brain and
`mertkayaai/deixis-4b` as the eyes. The [model guide](../../docs/models.md#hardware-profiles) lists
all three.

`ydev-pilot models pull` cannot download into LM Studio. In LM Studio, download
`qwen/qwen3.5-4b` and `mertkayaai/deixis-4b` and load both, then select the profile:

   ```sh
   ydev-pilot models pull lmstudio-balanced
   ydev-pilot do "open the report and scroll to the summary" --profile lmstudio-balanced
   ```

A model without native tool calls still works; Ydev Pilot falls back to its strict JSON action
format.
