# OpenAI Provider

This provider family supplies all three AI capability groups used by AppDaemon:

- `simple_text`
- `multimodal`
- `image`

## Default Models

- `simple_text`: `gpt-5.2`
- `multimodal`: `gpt-5.2`
- `image`: `gpt-image-1.5`

Other models are allowed where validation permits them. The exact allow-list is enforced in [../provider_settings.py](../provider_settings.py).

## Implemented Capabilities

- Text to structured JSON via the simple-text provider
- Image plus text to structured JSON via the multimodal provider
- Text-to-image and image-to-image via the image provider
- Inpainting support is exposed as supported in the image capability metadata
- Moderation (`moderation_from_appdaemon_args` in the registry): free, same key, and separate from the model that writes. It raises when it did not judge every text

## Answers in a fixed form

`generate_from_text(..., response_schema=...)` makes the model follow a JSON schema (strict mode: every property required, `additionalProperties: false`). The instructions then go in the system role and the input in the user role. Use this when the input is text that somebody typed. Gemini and Ollama take the same argument.

`strict=False` is for a model that refuses such a schema: it is asked for plain JSON and gets the schema in words. The roles stay apart. Nothing guarantees the form of that answer, so the app has to check it.

`simple_text_reasoning_effort` and `multimodal_reasoning_effort` in a bundle set how long a model may think. Thinking counts toward `*_max_output_tokens`, so an effort needs a limit with room for it.

## Notes

- OpenAI is the broadest-featured provider in this package.
- The image provider supports OpenAI-specific options such as size, quality, and output format.
- These providers require an API key.

## Files

- [openai_simple_text_provider.py](./openai_simple_text_provider.py)
- [openai_multimodal_text_provider.py](./openai_multimodal_text_provider.py)
- [openai_image_generation_provider.py](./openai_image_generation_provider.py)
- [openai_moderation.py](./openai_moderation.py)
