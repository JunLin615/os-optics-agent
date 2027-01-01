# Model configuration

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/models.md)

OS Optics has no model of its own and no OS Optics account. You connect a model in the workbench under
**Settings -> Models**; the settings and keys stay in the `data/` folder of your OS Optics folder. This page covers
what the bundled workbench supports. The field-by-field reference for custom endpoints, with example files for vLLM,
Ollama and SGLang, is the harness guide
[Model access and LAN integration](https://github.com/JunLin615/os-optics-harness/blob/main/docs/model-access.md).

## Cloud API

In **Settings -> Models**:

- **DeepSeek:** enter a DeepSeek API key on the DeepSeek card.
- **Another provider:** **Add model provider -> Third-party model provider**, pick the provider from the built-in list
  and enter its API key.
- **A provider's compatible endpoint or a company gateway:** **Add model provider -> Custom model API** (below).

Then choose the model in the model picker. Sign-in with a DeepSeek account is not part of OS Optics; API keys are.

## Custom model API: a local or LAN model server

**Add model provider -> Custom model API** asks for:

| Field | What to enter |
| --- | --- |
| Provider ID | a short permanent name, for example `lan-vllm`; sessions and settings refer to it, so do not rename it later (add a new one instead) |
| Base URL | the server's OpenAI-compatible address, for example `http://127.0.0.1:11434/v1` (Ollama on this computer) or `http://192.168.1.20:8000/v1` (vLLM on another computer) |
| Protocol | OpenAI Chat Completions for vLLM, Ollama and SGLang |
| API key | the server's key, or **any non-empty placeholder** (such as `unused`) when the server checks none: a custom model without a key is refused before any request is sent |
| Models | the model name the server serves (for example `Qwen/Qwen3-32B` or the Ollama tag `qwen3:32b`); **Fetch available models** asks the server for its list |

Set each model's context window to what the server really serves, and give it an output limit. A context window
larger than the server's makes long design sessions fail or be cut silently. Ollama's default context is small: start
it with `OLLAMA_CONTEXT_LENGTH` (or a Modelfile `num_ctx`) at least as large as the context window you enter.

The design agent calls tools all the time, so the server must support tool calling: vLLM with
`--enable-auto-tool-choice --tool-call-parser ...`, SGLang with `--tool-call-parser ...`, matched to the model family.
Some settings (`compat`, headers, timeouts) exist only in the settings file
`data/dsh/profiles/web/cordis.patch.yml`; the harness guide above shows them.

### On this computer

Point the base URL at `127.0.0.1` (or `localhost`). OS Optics never sends `127.0.0.1` and `localhost` through a proxy.

### On your local network

Point the base URL at the server's address or name. If your computer uses an HTTP(S) proxy, OS Optics adds these to
the proxy bypass list (`NO_PROXY`) of its own processes, keeping your other proxy settings:

- private addresses (`10.x`, `172.16-31.x`, `192.168.x`, link-local) and non-public names (`gpu-node`, `*.local`,
  `*.lan`, `*.internal`) of the custom endpoints saved in **Settings -> Models**;
- every host listed in `data/oso/lan-model-hosts.txt` (one per line; `#` starts a comment); in the desktop app, the
  file `oso/lan-model-hosts.txt` in its data folder;
- the hosts in the environment variable `OSO_LAN_MODEL_HOSTS=host1,host2` (portable bundle only).

A public name is never added automatically, because the proxy may be its only route: list it in
`lan-model-hosts.txt` if it must bypass the proxy. On Windows, wildcards (`*`, `?`) are not supported in the list.
Restart OS Optics after changing the list.

The desktop app ignores the variables `OSO_LAN_MODEL_HOSTS` and `OSO_LAN_ONLY` (it starts without any inherited
`OSO_*` variable); they are for the portable bundle only. In the desktop app, list the hosts in
`oso/lan-model-hosts.txt` and turn on LAN-only mode with an empty file `oso/lan-only`, both in the desktop app's data
folder: `%LOCALAPPDATA%\OS Optics` (Windows), `~/Library/Application Support/OS Optics` (macOS) or
`$XDG_DATA_HOME/os-optics` (Linux; by default `~/.local/share/os-optics`).

## LAN-only deployment

For a computer that must not use the internet, start with `--lan-only` (`launch.sh --lan-only`,
`launch.cmd --lan-only`), or create an empty file `data/oso/lan-only`, or set `OSO_LAN_ONLY=1` (portable bundle
only). In the desktop app, create the empty file `oso/lan-only` in its data folder (see above) and restart the app.
Then:

- The agent has no web search or web fetch tool.
- The launcher and bundled tools force `OPENSCI_CATALOG_CHECK_INTERVAL=0`. The engine uses local catalogs
  and cached display models. It skips automatic checks and downloads even if you set a positive interval.
  Explicit commands such as `os-optics catalog sync` or `os-optics view plan --fetch-display` can still use the network.
- The DeepSeek cloud route is not registered. Add your local or LAN model under **Custom model API** (do this before
  the first start, or right after it, since the first-start DeepSeek key step does not apply).

LAN-only removes the web tools, but commands the agent runs in its terminal are not network-confined. If no
connection may leave the computer, enforce it with firewall rules or a network without an internet route. See
[Known limitations](limitations.md).

## Where keys and settings are kept

| File | What it holds |
| --- | --- |
| `data/dsh/.credentials.yaml` | API keys entered in **Settings -> Models** |
| `data/dsh/profiles/web/cordis.patch.yml` | your providers, custom endpoints and default model |
| `data/dsh/profiles/headless/cordis.patch.yml` | provider routes and default model for the [CLI](farema.md) |
| `data/dsh/.env` | optional `NAME=value` lines, for example keys for the headless profile (`launch --headless`) |
| `data/oso/lan-model-hosts.txt` | extra hosts that bypass the proxy |

With `OSO_DATA_DIR` set, these are under that folder instead of `data/`. `--import-data` brings them to a new version
([Upgrade and uninstall](upgrade-uninstall.md)); keep them private, as they hold your keys.

## When the model does not answer

See [Troubleshooting: model problems](troubleshooting.md#model-problems).
