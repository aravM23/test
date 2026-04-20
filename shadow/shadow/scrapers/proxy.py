"""
Rotating proxy manager.

Cycles through a list of proxies for each request to avoid
rate limits and IP bans during scraping.
"""
import itertools
import logging
import random

import httpx

from shadow.config import settings

logger = logging.getLogger(__name__)


class ProxyRotator:
    def __init__(self, proxies: list[str] | None = None):
        self._proxies = proxies or settings.get_proxies()
        self._cycle = itertools.cycle(self._proxies) if self._proxies else None
        self._failed: set[str] = set()

    @property
    def has_proxies(self) -> bool:
        return bool(self._proxies)

    def next(self) -> str | None:
        if not self._cycle:
            return None
        for _ in range(len(self._proxies)):
            proxy = next(self._cycle)
            if proxy not in self._failed:
                return proxy
        self._failed.clear()
        return next(self._cycle) if self._proxies else None

    def mark_failed(self, proxy: str):
        self._failed.add(proxy)
        logger.warning(f"Proxy marked failed: {proxy[:30]}... ({len(self._failed)}/{len(self._proxies)} failed)")

    def get_client(self, timeout: float = 30.0) -> httpx.Client:
        proxy = self.next()
        proxies = {"http://": proxy, "https://": proxy} if proxy else None
        return httpx.Client(
            proxies=proxies,
            timeout=timeout,
            follow_redirects=True,
            headers={
                "User-Agent": _random_ua(),
                "Accept-Language": "en-US,en;q=0.9",
            },
        )


def _random_ua() -> str:
    agents = [
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/119.0.6045.169 Mobile/15E148 Safari/604.1",
        "Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Mobile Safari/537.36",
    ]
    return random.choice(agents)


rotator = ProxyRotator()
