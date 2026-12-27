"""Turn model Markdown into Telegram HTML and split long replies."""
import html
import re


def md_to_html(text: str) -> str:
    stash: list[str] = []

    def keep(value: str) -> str:
        stash.append(value)
        return f"\x00{len(stash) - 1}\x00"

    def block(match):
        language, code = match[1], html.escape(match[2].rstrip(), quote=False)
        if language:
            return keep(f'<pre><code class="language-{language}">{code}</code></pre>')
        return keep(f"<pre>{code}</pre>")

    text = text.replace("\x00", "")
    text = re.sub(r"```([\w+-]*)[^\n]*\n(.*?)(?:```|\Z)", block, text, flags=re.S)
    text = re.sub(r"`([^`\n]+)`", lambda m: keep(f"<code>{html.escape(m[1], quote=False)}</code>"), text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)",
                  lambda m: keep(f'<a href="{html.escape(m[2])}">{html.escape(m[1], quote=False)}</a>'), text)
    text = html.escape(text, quote=False)
    text = re.sub(r"(?m)^#{1,6}\s+(.+)$", lambda m: f"<b>{m[1].replace('**', '')}</b>", text)
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?m)^(\s*)[-*]\s+", r"\1• ", text)
    while "\x00" in text:
        text = re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m[1])], text)
    return text


def split_text(text: str, limit: int = 3500) -> list[str]:
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        part, text = text[:cut], text[cut:].lstrip("\n")
        fences = re.findall(r"(?m)^```.*$", part)
        if len(fences) % 2:  # keep code blocks valid on both sides of the split
            part += "\n```"
            text = f"{fences[-1]}\n{text}"
        chunks.append(part)
    chunks.append(text)
    return [c for c in chunks if c.strip()]
