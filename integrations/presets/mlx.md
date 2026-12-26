# MLX preset

On Apple Silicon, mlx-vlm serves a vision-language model over an OpenAI-compatible endpoint on
`127.0.0.1:8080`.

1. Install mlx-vlm, then start the server with a vision-language model:

   ```sh
   mlx_vlm.server --model <hf-model>
   ```

   The server listens on `127.0.0.1:8080` by default.

2. Let Ydev Pilot detect the server and write its config:

   ```sh
   ydev-pilot setup
   ```

3. List the profiles and their model tags:

   ```sh
   ydev-pilot models list
   ```

4. If the active profile points at another runtime, open the config and point its brain and eyes at
   `127.0.0.1:8080`:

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

## Profiles for mlx-vlm

`mlx-tiny`, `mlx-balanced` and `mlx-max` use the memory tiers of the Ollama profiles with MLX
models from Hugging Face. `mlx-balanced` uses `mlx-community/Qwen3.5-4B-MLX-4bit` as the brain and
`mlx-community/Holo-3.1-4B-4bit` as the eyes. The
[model guide](../../docs/models.md#hardware-profiles) lists all three.

mlx-vlm downloads a repo from Hugging Face into its cache the first time it loads it.
`ydev-pilot models pull` cannot download for mlx-vlm: it saves the profile when the server lists the
models, and otherwise it names the ones still to load. With one model on the server, that model
serves the brain and the eyes.

   ```sh
   ydev-pilot models pull mlx-balanced
   ydev-pilot do "open the report and scroll to the summary" --profile mlx-balanced
   ```

A model without native tool calls still works; Ydev Pilot falls back to its strict JSON action
format.
