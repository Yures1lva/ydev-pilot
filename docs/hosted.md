# Hosted test mode

Hosted test mode lets you try Ydev Pilot with an API key when local inference is unavailable. It
sends pictures of one window you allow and typed text to the selected provider. Fully local inference remains the goal.

## Hugging Face

Set `HF_TOKEN` in the environment, then save the preset:

```sh
ydev-pilot setup --hosted hf --yes
```

The preset uses `https://router.huggingface.co/v1`. The configuration stores `HF_TOKEN`, the
variable name. The token value stays in the environment.

## Ollama Cloud

Set `OLLAMA_API_KEY` in the environment, then save the preset:

```sh
ydev-pilot setup --hosted ollama --yes
```

The preset uses `https://ollama.com/v1`. The configuration stores `OLLAMA_API_KEY`, the variable
name. The key value stays in the environment.

## Gemini

Set `GEMINI_API_KEY` in the environment, then save the preset:

```sh
ydev-pilot setup --hosted gemini --yes
```

The preset uses the OpenAI-compatible address of the Gemini API. The configuration stores
`GEMINI_API_KEY`, the variable name. The key value stays in the environment. Google may use what is
sent on the free tier to improve its products.

On macOS the key can live in the keychain instead. `scripts/ligar_gemini.py` asks for it hidden,
tests it, stores it there and saves the preset with voice and microphone off. The variable wins
when both are there. Other programs of the same user can read the key through `security`.

`scripts/teste_gemini.py` tries the preset with a drawn screen, without a real capture.
On 2026-12-26, `gemini-3.5-flash-lite` chose the tool call and the decision and hit 4/4 drawn
targets in about 1.3 s each. `gemini-3.6-flash` and `gemini-3.8-flash` timed out on the free tier.

## ChatGPT (OpenAI API)

```sh
ydev-pilot setup --hosted openai --yes
```

The preset uses `gpt-6-luna` at `https://api.openai.com/v1` with the key in `OPENAI_API_KEY`, or in
the macOS keychain. Reasoning is off, because this address takes tools only without it.

The API is billed by use. A ChatGPT subscription does not cover it, and its limits do not apply to
it. To use the subscription instead, let the ChatGPT app drive Ydev Pilot through
[MCP](mcp.md).

## Claude (Anthropic API)

```sh
pip install 'ydev-pilot[claude]'
ydev-pilot setup --hosted claude --yes
```

The preset uses `claude-opus-5-6` through the official SDK, with the key in `ANTHROPIC_API_KEY` or
in the macOS keychain. `claude-sonnet-5-6` and `claude-haiku-5-5` cost less. Claude points in pixels
of the picture, so its eyes use the `pixels` adapter. Anthropic keeps what Opus gets for 30 days.
When a safety check stops an answer of Opus or Sonnet, another model of Anthropic answers instead.

The API is billed by use, apart from a Claude subscription. To use the subscription, let the Claude
app drive Ydev Pilot through [MCP](mcp.md).

The OpenAI and Claude presets were tried only against simulated servers so far, never live.

## In the settings window

**Model settings** offers Gemini, ChatGPT, Claude and this computer. A key typed there goes only to
the macOS keychain, one entry per company, so switching back needs no key again. **Test models**
tries a typed key without storing it. Saving needs the agreement for that company, and Ydev Pilot
uses the choice after a restart. On other systems the key comes from the environment variable.

Without `--yes`, setup asks before saving a preset. Each run prints the remote host. MCP and
Hermes runs can record consent with `YDEV_PILOT_HOSTED_CONSENT=1`.

## Live verification

The probe used a generated 1280 x 800 settings window with six labelled buttons. A grounding hit
required the returned point to be inside the requested button. The same run asked the text model
to call a synthetic `record_probe` tool and asked the decision model whether to apply or cancel
pending synthetic settings.

| Provider | Model | Tool call | Decision | Targets hit | Median grounding latency | Date |
| --- | --- | --- | --- | ---: | ---: | --- |
| Hugging Face | `Qwen/Qwen3.5-9B` (text), `Qwen/Qwen3-VL-8B-Instruct` (vision) | Blocked by HTTP 402 | Blocked by HTTP 402 | 0/6 | 0.142 s to rejection | 2026-12-26 |
| Ollama Cloud | `gemma4:31b` | Pass | `apply` | 6/6 | 0.466 s | 2026-12-26 |

Both `GET /v1/models` calls succeeded and advertised the model IDs above. Ollama Cloud returned the
requested tool call, selected `apply` and placed all six points inside their targets. The Hugging
Face preset remains unproven: all eight inference attempts were rejected during the client's load
request with HTTP 402 before the tool, decision or image payload could run.

## Privacy

Plain commands, such as `click Save`, run without a model and send nothing. For any other task
Ydev Pilot asks once whether the provider may see one window: that of the open app your request names, or the
front one. The yes holds for that program until it or Ydev Pilot closes. With `approve_all`, and for
password managers, it holds for one task. After a yes, the provider gets
your request, pictures of that window alone, its title and the names of its controls. It gets no
other window, no whole screen and no name of another window, and the task stays in that window. When the task opens another program, Ydev Pilot asks for that one too. With `approve_all` it opens none.
Menus and lists of the same program that lie on the window are in the picture. Dialogs that are windows of their own are not. Spoken or written answers
get nothing from the screen. Photographing one window alone works only on macOS so far, so tasks
on other systems stop before anything is sent.

At the start, and to understand each request, the provider gets a short greeting and the text of
the request. Review the provider's data terms before using private material. Use a standard local profile when screen data
must stay on your computer.
