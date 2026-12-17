"""Read-only retrieval from official documentation. Rank topics and passages locally."""

import asyncio
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser

import httpx

INDEXES = ("https://docs.python.org/3/library/", "https://docs.kernel.org/admin-guide/")
# Curated topic aliases supplement the live tables of contents, including /proc outside the admin guide.
PAGES = {
    "FFmpeg H.264 encoder": ("https://ffmpeg.org/ffmpeg-codecs.html",
                            "ffmpeg libx264 x264 encoder preset crf threads h264"),
    "Linux cgroup v2": ("https://docs.kernel.org/admin-guide/cgroup-v2.html",
                        "cgroup cpu quota weight memory high io throttling linux"),
    "Pressure stall information": ("https://docs.kernel.org/accounting/psi.html",
                                   "linux psi pressure stalls io contention"),
    "Godot resolution scaling": ("https://docs.godotengine.org/en/stable/tutorials/3d/resolution_scaling.html",
                                 "godot fps resolution scale rendering bilinear graphics"),
    "Godot anti-aliasing": ("https://docs.godotengine.org/en/stable/tutorials/3d/3d_antialiasing.html",
                            "godot fps graphics msaa antialiasing shadows"),
    "Thread pool": ("https://docs.python.org/3/library/concurrent.futures.html",
                    "concurrent futures threadpoolexecutor max_workers workers threads pool concurrency throughput batch"),
    "Process memory": ("https://docs.kernel.org/filesystems/proc.html",
                       "memory pressure ram rss peak_mib vmrss vmhwm resident process pages buffer linux"),
    "Resource usage": ("https://docs.python.org/3/library/resource.html",
                       "resource getrusage ru_maxrss memory peak resident rss cpu usage"),
    "Queue": ("https://docs.python.org/3/library/queue.html",
              "queue queued backlog wait blocked tasks latency capacity thread"),
    "Python threads": ("https://docs.python.org/3/library/threading.html",
                       "threads threading parallelism cpu concurrency io performance workload gil"),
}
MAX_PAGE = 768 * 1024
RELATIVE_PAGE = re.compile(r"(?:[A-Za-z0-9_-]+/){0,2}[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.html")


def terms(text):
    return set(re.findall(r"[a-z][a-z0-9_]+", text.lower()))


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.parts = None
        self.tag = None
        self.heading = ""
        self.link = None
        self.links = {}

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = (dict(attrs).get("href") or "").split("#")[0]
            if len(href) < 160 and RELATIVE_PAGE.fullmatch(href) and href != "index.html":
                self.link = href
                self.label = []
        if tag in {"h2", "h3", "p", "dt", "tr"} and self.parts is None:
            self.parts = []
            self.tag = tag

    def handle_data(self, data):
        if self.link:
            self.label.append(data)
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.link:
            label = " ".join("".join(self.label).split())
            if label:
                self.links.setdefault(self.link, label[:140])
            self.link = None
        if tag == self.tag and self.parts is not None:
            text = " ".join(" ".join(self.parts).split()).replace("¶", "").strip()
            if tag in {"h2", "h3"}:
                self.heading = text[:140]
            elif len(text) >= 16:
                self.blocks.append((self.heading, text[:1200]))
            self.parts = None
            self.tag = None


class Documentation:
    def __init__(self):
        self.cache = {}

    async def read(self, url):
        now = time.monotonic()
        if url in self.cache and now - self.cache[url][0] < 1800:
            return self.cache[url][1], True
        body = bytearray()
        godot = url.startswith("https://docs.godotengine.org/")
        ffmpeg = url == PAGES["FFmpeg H.264 encoder"][0]
        limit = 2 * 1024 * 1024 if godot or ffmpeg else MAX_PAGE
        async with httpx.AsyncClient(timeout=20 if ffmpeg else 5,
                                     follow_redirects=False, trust_env=False) as client:
            headers = {"Accept": "text/html", "Accept-Encoding": "gzip" if godot or ffmpeg else "identity"}
            async with client.stream("GET", url, headers=headers) as page:
                page.raise_for_status()
                if "text/html" not in page.headers.get("content-type", ""):
                    raise ValueError("Unexpected document type")
                async for chunk in page.aiter_bytes(16384):
                    if len(body) + len(chunk) > limit:
                        raise ValueError("Document exceeds the size limit")
                    body.extend(chunk)
        parser = Paragraphs()
        parser.feed(body.decode("utf-8", "replace"))
        parser.close()
        result = (datetime.now(timezone.utc).isoformat(), parser)
        if len(self.cache) >= 24:
            self.cache.pop(next(iter(self.cache)))
        self.cache[url] = (now, result)
        return result, False

    async def catalogue(self, root):
        try:
            (_, page), _ = await asyncio.wait_for(self.read(root + "index.html"), timeout=5)
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
            return {}
        return {root + path: (title, title + " " + path[:-5]) for path, title in page.links.items()}

    async def browse(self, query):
        keywords = terms(query[:240]) - {"the", "and", "or", "how", "for", "of", "an", "in", "to", "with", "is"}
        indexes = [] if {"godot", "ffmpeg", "libx264"} & keywords else await asyncio.gather(*(self.catalogue(root) for root in INDEXES))
        pages = {url: (title, tags) for title, (url, tags) in PAGES.items()}
        for index in indexes:
            for url, item in index.items():
                pages.setdefault(url, item)
        ranks = {url: len(keywords & terms(tags)) for url, (_, tags) in pages.items()}
        if {"ffmpeg", "libx264"} & keywords:
            ranks = {PAGES["FFmpeg H.264 encoder"][0]: 1}
        urls = sorted((url for url in ranks if ranks[url]), key=ranks.get, reverse=True)[:2]
        searched = [root + "index.html" for root, index in zip(INDEXES, indexes) if index]
        if not urls:
            return {"ok": True, "matches": [], "unavailable": [], "indexes": searched,
                    "note": "No matching official documentation topic."}

        async def extract(url):
            title, tags = pages[url]
            try:
                timeout = 45 if url.startswith("https://ffmpeg.org/") else 7
                (timestamp, page), cached = await asyncio.wait_for(self.read(url), timeout=timeout)
            except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
                return None
            if not page.blocks:
                return None
            topic = terms(tags)

            def score(passage):
                heading, block = passage
                words = terms(block)
                specific = {"ru_maxrss", "vmhwm", "vmrss", "max_workers", "qsize", "threadpoolexecutor"}
                relevance = len(keywords & words) * 3 + len(topic & words) + 6 * len(specific & keywords & words)
                # A reference in a different class's section can describe a different implementation.
                if relevance:
                    heading_matches = terms(heading) & keywords
                    relevance += 3 * len(heading_matches) + 11 * len(heading_matches & specific)
                if block.startswith(("Changed in version", "Added in version", "Deprecated since version", "class ")):
                    relevance = 0
                return (relevance, 30 <= len(block) < 420, -len(block))

            blocks = page.blocks
            if url == PAGES["FFmpeg H.264 encoder"][0]:
                blocks = [block for block in blocks if "libx264" in block[0].lower() or "x264" in block[1].lower()]
                if not blocks:
                    return None
            best = max(blocks, key=score)
            if score(best)[0] == 0:
                return None
            heading, text = best
            return {"title": title, "section": heading, "url": url, "excerpt": text[:480],
                    "read_at": timestamp, "cached": cached}

        hits = await asyncio.gather(*(extract(url) for url in urls))
        return {"ok": True, "matches": [page for page in hits if page], "indexes": searched,
                "unavailable": [url for url, page in zip(urls, hits) if not page]}
