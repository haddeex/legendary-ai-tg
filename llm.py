"""One streaming interface over several AI providers, with automatic fallback."""
import base64
import logging

from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class LLM:
    def __init__(self, providers: dict, default: str):
        self.providers, self.default, self.clients = providers, default, {}
        for key, p in providers.items():
            options = {"api_key": p.api_key, "timeout": 45, "max_retries": 0}  # fail fast, then use a spare
            if p.base_url:
                options["base_url"] = p.base_url
            self.clients[key] = (AsyncAnthropic if p.anthropic else AsyncOpenAI)(**options)

    def order(self, preferred: str, need_vision: bool) -> list[str]:
        first = preferred if preferred in self.providers else self.default
        keys = sorted(self.providers, key=lambda k: k != first)
        return [k for k in keys if self.providers[k].vision or not need_vision]

    async def stream(self, system: str, messages: list, image=None, preferred: str = ""):
        """Yield text pieces. If a provider fails before replying, try the next one."""
        keys = self.order(preferred, image is not None)
        if not keys:
            raise LLMError("No configured model can read images. Add a Gemini, OpenAI or Claude key.")
        for key in keys:
            replied = False
            try:
                async for piece in self._call(key, system, [dict(m) for m in messages], image):
                    replied = True
                    yield piece
                if replied:
                    return
                log.warning("%s returned an empty reply", key)
            except Exception as error:
                log.warning("%s failed: %s: %s", key, type(error).__name__, error)
                if replied:
                    raise LLMError("The reply was interrupted. Please try again.") from error
        raise LLMError("The AI service is unavailable right now. Please try again shortly.")

    async def _call(self, key: str, system: str, messages: list, image):
        provider, client = self.providers[key], self.clients[key]
        if image:
            data, mime = image
            encoded = base64.b64encode(data).decode()
            text = {"type": "text", "text": messages[-1]["content"]}
            if provider.anthropic:
                part = {"type": "image", "source": {"type": "base64", "media_type": mime, "data": encoded}}
            else:
                part = {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}
            messages[-1]["content"] = [part, text]

        if provider.anthropic:
            while messages and messages[0]["role"] != "user":
                messages.pop(0)
            async with client.messages.stream(model=provider.model, max_tokens=4096,
                                              system=system, messages=messages) as stream:
                async for piece in stream.text_stream:
                    yield piece
        else:
            stream = await client.chat.completions.create(
                model=provider.model, stream=True,
                messages=[{"role": "system", "content": system}, *messages])
            async for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
