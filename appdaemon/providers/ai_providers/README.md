# AI Providers

This package defines the AppDaemon-facing provider layer for three capability groups:

- `simple_text`: text input to structured JSON
- `multimodal`: image plus text input to structured JSON
- `image`: prompt plus optional reference image(s) to generated image output

The registry in [registry.py](./registry.py) resolves provider config from `ai_provider_conf`, validates model compatibility, and builds the concrete provider implementation for each capability.

## Capability Shape

The shared provider interfaces are:

- [simple_text_provider.py](./simple_text_provider.py)
- [multimodal_text_provider.py](./multimodal_text_provider.py)
- [image_generation_provider.py](./image_generation_provider.py)

At a high level:

- `simple_text` is used for narrative or text-only structured outputs
- `multimodal` is used for frame scoring and other image-to-JSON tasks
- `image` is used for image editing or generation workflows that write an output image file

Every `simple_text` provider also takes `response_schema`, a JSON schema for the answer. Then `instructions` and `input_text` go
in two roles, so that typed text stays data. With `strict=False` the schema is only written into the instructions, for a model that does not take one.
A refused request raises `ExternalDataGenError` with the HTTP `status`. A bundle can set `simple_text_reasoning_effort` and `multimodal_reasoning_effort`.

`registry.moderation_from_appdaemon_args` gives the check of typed and written text for the family, or `None`: only OpenAI has one here.
`prices.py` turns the tokens of an answer into dollars. A new model needs its price there, or it counts as the dearest one.

Each image provider carries an `ImageProviderCapabilities`, read off the **instance**. Alongside the `supports_*` flags it declares `max_input_images` — how many reference images that provider will actually send, or `None` when it sends everything it is given. A caller that describes its references in the prompt (`detection_summary_app` does, with a count and one note per image) must trim to it first, or the prompt describes images the model never receives. OpenAI and Gemini leave it `None`; ComfyUI resolves it per instance from the selected workflow's image-slot count.

## Provider Summary

| Provider | simple_text | multimodal | image |
| --- | --- | --- | --- |
| OpenAI | Yes | Yes | Yes |
| Gemini | Yes | Yes | Yes |
| Ollama | Yes | Yes | No |
| ComfyUI | No | No | Yes |

## Major Limitations

- Ollama does not provide image generation in this package.
- AppDaemon sends Ollama one request at a time per endpoint, across all apps and threads, so parallel callers queue rather than run concurrently. See [./ollama/README.md](./ollama/README.md).
- ComfyUI does not provide text-only or image-to-text structured output in this package.
- Capability switching is static per configured provider. ComfyUI workflows are chosen by name in config (bundle default or per-app `image_workflow`), never picked at runtime from the number of input images or from whether a request is text-to-image versus image-to-image.

## Model Defaults

Current default models in this package:

- OpenAI:
  - `simple_text`: `gpt-5.2`
  - `multimodal`: `gpt-5.2`
  - `image`: `gpt-image-1.5`
- Gemini:
  - `simple_text`: `gemini-2.5-flash-lite`
  - `multimodal`: `gemini-2.5-flash`
  - `image`: `gemini-2.5-flash-image`
- Ollama:
  - `simple_text`: `qwen3.5:9b`
  - `multimodal`: `qwen3.5:9b`
- ComfyUI:
  - `image`: `qwen-image-2.1` — the label of whichever workflow the [workflow registry](./comfyui/README.md) selects by name (the `comfyui-qwen-edit` bundle pins `qwen-image-2.1-2609-25step-edit-3frame-gpu1`; the registry's own `default_workflow`, which is also the fallback, is the GPU-agnostic `qwen-image-2.1-2609-25step-edit-3frame`)

## Per-Provider Docs

- [OpenAI](./openai/README.md)
- [Gemini](./gemini/README.md)
- [Ollama](./ollama/README.md)
- [ComfyUI](./comfyui/README.md)
