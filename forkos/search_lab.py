"""A measured, disposable search replica. Runs standalone in the guest as well as on the host."""

import hashlib
import json
import math
import os
import platform
import queue
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WORKERS = (2, 4, 6, 8)
BATCHES = (8, 16, 32, 64)
RATES = (20, 60)
PAGES = 64
PAGE_BYTES = 128 * 1024
QUERY = b"daily workspace report"
SAMPLE = b"Daily workspace report\nReport version 10\nasset-01.txt\nasset-02.txt\n"


def peak_mib():
    if sys.platform == "win32":
        import psutil
        size = psutil.Process().memory_info().peak_wset
    else:
        import resource
        size = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform != "darwin":
            size *= 1024
    return round(size / (1024 * 1024), 2)


def serve_search():
    """Replay the same arrivals on every window. Each thread borrows a private page buffer."""
    job = json.loads(sys.stdin.readline())
    workers, batch, rate = job["workers"], job["batch"], job["rate"]
    index = job["index"].encode().lower()
    # If the owning console disappears, don't keep generating background load.
    threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()
    page = index.ljust(PAGE_BYTES, b" ")
    buffers = queue.SimpleQueue()
    for _ in range(workers):
        buffers.put(bytearray(batch * PAGE_BYTES))
    queries = (QUERY, b"asset-01.txt", b"nonexistent report", b"report version")
    expected = [PAGES if q in index else 0 for q in queries]

    def search(number):
        started = time.perf_counter()
        query = queries[number % len(queries)]
        buf = buffers.get()
        try:
            # Model an upstream request and page fetches. The copy, searches and queueing are real.
            time.sleep(0.064)
            hits = 0
            for chunk in range(1, PAGES // batch + 1):
                delay = started + 0.064 + chunk * 0.012 - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                for offset in range(0, len(buf), PAGE_BYTES):
                    buf[offset:offset + PAGE_BYTES] = page
                    hits += buf.find(query, offset, offset + len(index)) != -1
            return started, time.perf_counter(), hits
        finally:
            buffers.put(buf)

    window = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            start = time.perf_counter()
            cpu_start = time.process_time()
            pending = []
            for n in range(rate):
                remaining = start + n / rate - time.perf_counter()
                if remaining > 0:
                    time.sleep(remaining)
                pending.append(pool.submit(search, n))
            results = [f.result() for f in pending]
            elapsed = max(1, max(row[1] for row in results) - start)
            latency = sorted((row[1] - start - n / rate) * 1000 for n, row in enumerate(results))
            good = sum(row[2] == expected[n % len(queries)] for n, row in enumerate(results))
            window += 1
            print(json.dumps({
                "window": window, "peak_mib": peak_mib(), "p95_ms": round(latency[math.ceil(rate * .95) - 1], 1),
                "rps": round(good / elapsed, 2), "queued": sum(row[0] >= start + 1 for row in results),
                "correct": good, "requests": rate, "cpu_ms": round((time.process_time() - cpu_start) * 1000, 1),
                "result_hash": hashlib.sha256(json.dumps([r[2] for r in results]).encode()).hexdigest()[:16],
            }), flush=True)
            time.sleep(0.15)


class SearchLab:
    """Accept only an owned replica and a finite set of tunings. Never attach to an arbitrary PID."""

    def __init__(self):
        self.owner = None
        self.process = None
        self.generation = 0

    def start(self, run_id, index, workers, batch, rate):
        if self.owner is not None:
            raise ValueError("A search replica is already running.")
        if not index or len(index) > 8192 or QUERY not in index.lower():
            raise ValueError("Wait for a valid search index before starting a performance task.")
        self.index = index
        self.owner = run_id
        try:
            return self.configure(run_id, workers, batch, rate)
        except Exception:
            self.close()
            raise

    def check(self, run_id):
        if not self.owner or self.owner != run_id:
            raise ValueError("This task does not own the search replica.")

    def configure(self, run_id, workers, batch, rate):
        self.check(run_id)
        if workers not in WORKERS or batch not in BATCHES or rate not in RATES:
            raise ValueError("Unsupported search configuration or request rate.")
        self._stop()
        self.generation += 1
        self.config = {"workers": workers, "batch": batch, "rate": rate}
        self.process = process = subprocess.Popen(
            [sys.executable, "-B", "-u", str(Path(__file__).resolve())],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        )
        process.stdin.write(json.dumps({**self.config, "index": self.index.decode()}) + "\n")
        process.stdin.flush()
        self.latest = None
        self.reader = threading.Thread(target=self._read, args=(process,), daemon=True)
        self.reader.start()
        return self.observe(run_id)

    def _read(self, process):
        for line in process.stdout:
            self.latest = json.loads(line)

    def observe(self, run_id):
        self.check(run_id)
        if not self.process or self.process.poll() is not None:
            raise ValueError("The search replica exited. Check the local Python dependencies.")
        return {"config": self.config, "pid": self.process.pid, "generation": self.generation,
                "platform": platform.system(), "input_hash": hashlib.sha256(self.index).hexdigest()[:16],
                "sample": self.latest}

    def _stop(self):
        if self.process:
            process = self.process
            process.stdin.close()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            if getattr(self, "reader", None):
                self.reader.join(timeout=1)
            process.stdout.close()
            self.process = None

    def close(self):
        self._stop()
        self.owner = None

    def stop(self, run_id):
        self.check(run_id)
        self.close()
        return {"stopped": True}


if __name__ == "__main__":
    serve_search()
