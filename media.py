"""Speech-to-text, text-to-speech, image generation and document reading."""
import asyncio
import base64
import io
import re

import edge_tts
import httpx
from openai import AsyncOpenAI

from config import env

MAX_DOC_CHARS = 60_000
TEXT_TYPES = (".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css",
              ".java", ".c", ".cpp", ".go", ".rs", ".php", ".sql", ".yaml", ".yml", ".log", ".xml")


class Media:
    def __init__(self, settings):
        providers = settings.providers
        self.gemini_key = providers["gemini"].api_key if "gemini" in providers else ""
        self.gemini_url = env("GEMINI_NATIVE_URL", "https://generativelanguage.googleapis.com/v1beta")

        # Speech-to-text: custom endpoint, else Groq Whisper, else Gemini
        self.stt = None
        self.stt_model = env("STT_MODEL", "whisper-large-v3-turbo")
        if env("STT_BASE_URL"):
            self.stt = AsyncOpenAI(api_key=env("STT_API_KEY", "none"), base_url=env("STT_BASE_URL"))
        elif "groq" in providers:
            self.stt = AsyncOpenAI(api_key=providers["groq"].api_key, base_url=providers["groq"].base_url)

        # Image generation: Gemini or OpenAI (both are paid features)
        choice = env("IMAGE_PROVIDER", "gemini" if self.gemini_key else "openai")
        self.image_provider, self.image_client = "", None
        if choice == "gemini" and self.gemini_key:
            self.image_provider, self.image_model = "gemini", env("IMAGE_MODEL", "gemini-nano-banana-2.1")
        elif choice == "openai" and "openai" in providers:
            self.image_provider, self.image_model = "openai", env("IMAGE_MODEL", "gpt-image-2")
            p = providers["openai"]
            self.image_client = AsyncOpenAI(api_key=p.api_key, base_url=p.base_url, timeout=180)

    @property
    def can_transcribe(self) -> bool:
        return bool(self.stt or self.gemini_key)

    async def _gemini(self, model: str, parts: list) -> list:
        async with httpx.AsyncClient(timeout=180) as client:
            response = await client.post(f"{self.gemini_url}/models/{model}:generateContent",
                                         headers={"x-goog-api-key": self.gemini_key},
                                         json={"contents": [{"parts": parts}]})
            response.raise_for_status()
        return response.json()["candidates"][0]["content"]["parts"]

    async def transcribe(self, audio: bytes, filename: str, mime: str) -> str:
        if self.stt:
            result = await self.stt.audio.transcriptions.create(model=self.stt_model, file=(filename, audio))
            return result.text.strip()
        parts = await self._gemini(env("GEMINI_MODEL", "gemini-3.5-flash-lite"), [
            {"text": "Transcribe this audio exactly. Reply with the transcript only."},
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(audio).decode()}}])
        return "".join(p.get("text", "") for p in parts).strip()

    async def speak(self, text: str) -> bytes:
        text = re.sub(r"```.*?```", " code block. ", text, flags=re.S)
        text = re.sub(r"[*_`#>]|https?://\S+", "", text)[:1500]
        voice = env("TTS_VOICE_HI", "hi-IN-SwaraNeural") if re.search(r"[\u0900-\u097F]", text) \
            else env("TTS_VOICE", "en-IN-NeerjaNeural")
        audio = bytearray()

        async def collect():
            async for chunk in edge_tts.Communicate(text, voice).stream():
                if chunk["type"] == "audio":
                    audio.extend(chunk["data"])

        await asyncio.wait_for(collect(), timeout=45)
        return bytes(audio)

    async def image(self, prompt: str) -> bytes:
        if self.image_provider == "openai":
            result = await self.image_client.images.generate(model=self.image_model, prompt=prompt)
            return base64.b64decode(result.data[0].b64_json)
        for part in await self._gemini(self.image_model, [{"text": prompt}]):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline:
                return base64.b64decode(inline["data"])
        raise ValueError("The model returned no image (the prompt may have been refused).")


def read_document(data: bytes, filename: str) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        pages, size = [], 0
        for page in PdfReader(io.BytesIO(data)).pages[:200]:
            pages.append(page.extract_text() or "")
            size += len(pages[-1])
            if size > MAX_DOC_CHARS:
                break
        text = "\n".join(pages)
    elif name.endswith(".docx"):
        from docx import Document
        doc = Document(io.BytesIO(data))
        lines = [p.text for p in doc.paragraphs]
        lines += [" | ".join(c.text for c in row.cells) for table in doc.tables for row in table.rows]
        text = "\n".join(lines)
    elif name.endswith(TEXT_TYPES):
        text = data.decode("utf-8", errors="replace")
    else:
        raise ValueError("Supported files: PDF, DOCX, text, CSV and code files.")
    return text.replace("\x00", "").strip()[:MAX_DOC_CHARS]
