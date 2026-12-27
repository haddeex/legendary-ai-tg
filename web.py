"""Web search and safe page fetching (private network addresses are blocked)."""
import asyncio
import ipaddress
from urllib.parse import urljoin, urlsplit

import aiohttp
import httpx
from bs4 import BeautifulSoup

from config import env


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


class _PublicResolver(aiohttp.ThreadedResolver):
    """Checks the very addresses aiohttp connects to, so DNS rebinding can't slip through."""
    async def resolve(self, host, port=0, family=0):
        results = await super().resolve(host, port, family)
        if not all(_is_public(r["host"]) for r in results):
            raise OSError("That address is not allowed.")
        return results


def _check_url(url: str):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Only http and https links are supported.")
    try:
        public = _is_public(parts.hostname)
    except ValueError:  # a host name, checked by the resolver
        return
    if not public:
        raise ValueError("That address is not allowed.")


async def fetch_page(url: str, limit: int = 30_000) -> str:
    connector = aiohttp.TCPConnector(resolver=_PublicResolver())
    async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=25),
                                     headers={"User-Agent": "Mozilla/5.0 (AI Telegram Bot)"}) as session:
        for _ in range(5):
            _check_url(url)
            async with session.get(url, allow_redirects=False) as response:
                if response.status in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers["Location"])
                    continue
                response.raise_for_status()
                if "text" not in response.content_type and "html" not in response.content_type:
                    raise ValueError("That link is not a web page or text file.")
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > 2_000_000:
                        break
                soup = BeautifulSoup(bytes(body), "html.parser")
                for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
                    tag.decompose()
                return soup.get_text("\n", strip=True)[:limit]
        raise ValueError("Too many redirects.")


async def search(query: str, count: int = 5) -> list[dict]:
    """Tavily if TAVILY_API_KEY is set, otherwise DuckDuckGo (free, can be rate limited)."""
    key = env("TAVILY_API_KEY")
    if key:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(env("TAVILY_URL", "https://api.tavily.com/search"),
                                         headers={"Authorization": f"Bearer {key}"},
                                         json={"query": query, "max_results": count})
            response.raise_for_status()
        return [{"title": r["title"], "url": r["url"], "text": r.get("content", "")}
                for r in response.json().get("results", [])]

    def run():
        from ddgs import DDGS
        return list(DDGS().text(query, max_results=count))

    results = await asyncio.wait_for(asyncio.to_thread(run), timeout=30)
    return [{"title": r.get("title", ""), "url": r.get("href", ""), "text": r.get("body", "")} for r in results]
