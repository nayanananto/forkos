"""Private Kaggle GPU job. Install dependencies only in a disposable Ubuntu runtime."""

import base64
import hashlib
import json
import os
import shutil
import signal
import subprocess as sp
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

REV = "1e8c9db747f6cd0da4b50e02cb2b41d7fce722f0"
ARCHIVE = "11384a5aed5e92d9933b56992c0b23f8a72955621faa2a037af8185728da8bfd"
BUNDLE = ""
OLLAMA = "48dae470e2cf4a5d42d36dcf8a9364facef4bd277bf2a7a5e7518a9991d4ef99"
MODEL = "qwen3:14b"
DIGEST = "bdbd181c33f2ed1b31c972991882db3cf4d192569092138a7d29e973cd9debe8"
CONTENTION = False
BLIND_EXPORTS = False
EXTENDED = False
HYPOTHESES = False
CONTROLLED = False
ORDER_DATA = ""
PRIOR_INPUTS = ""
OUT = Path("/kaggle/working")
API = "http://127.0.0.1:11434/api/"


def note(msg):
    print(time.strftime("%H:%M:%S", time.gmtime()), msg, flush=True)


def write(file, data):
    file.write_text(json.dumps(data, indent=2), encoding="utf8")


def run(*args, **kwargs):
    return sp.run(args, check=True, **kwargs)


def get_json(endpoint, body=None):
    with urllib.request.urlopen(
        API + endpoint, None if body is None else json.dumps(body).encode(), timeout=300
    ) as r:
        return json.load(r)


def download(url, file, sha):
    run("curl", "-fsSL", "--retry", "3", "--max-time", "540", url, "-o", file)
    run("sha256sum", "-c", "-", text=True, input=f"{sha}  {file}\n")


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=25)
        except sp.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def monitor(finished):
    with (OUT / "device.csv").open("w") as f:
        print("epoch,util_pct,used_mib,power_w", file=f)
        while not finished.is_set():
            r = sp.run(
                [
                    "nvidia-smi",
                    "-i",
                    "0",
                    "--query-gpu=utilization.gpu,memory.used,power.draw",
                    "--format=csv,noheader,nounits",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if r.returncode == 0:
                print(f"{time.time()},{r.stdout.strip()}", file=f, flush=True)
            finished.wait(1)


def setup(tmp, home):
    note("Preparing PostgreSQL and FFmpeg")
    e = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    run("apt-get", "-qq", "-o", "Acquire::Retries=3", "update", env=e, timeout=170)
    run(
        "apt-get",
        "-qq",
        "-y",
        "--no-install-recommends",
        "install",
        "zstd",
        "libpq5",
        "libldap2",
        "libxml2",
        "libxslt1.1",
        "libicu74",
        "liblz4-1",
        "libpam0g",
        "libselinux1",
        "libjson-c5",
        env=e,
        timeout=150,
        stdout=sp.DEVNULL,
    )
    pg = home / ".local/share/forkos-live/pg"
    pg.mkdir(parents=True)
    run("apt-get", "-qq", "download", "postgresql-16", cwd=tmp, env=e, timeout=150)
    run("dpkg-deb", "-x", next(tmp.glob("postgresql-16*.deb")), pg)
    for binary in ("initdb", "postgres", "pg_ctl"):
        run(pg / "usr/lib/postgresql/16/bin" / binary, "--version")
    if BUNDLE:
        data = base64.b64decode(BUNDLE, validate=True)
        if hashlib.sha256(data).hexdigest() != ARCHIVE:
            raise RuntimeError("Source checksum mismatch")
        (tmp / "source.zip").write_bytes(data)
        write(
            OUT / "experiment.json",
            {
                "revision": REV,
                "archive_sha256": ARCHIVE,
                "strategy": "controlled"
                if CONTROLLED
                else "order_check"
                if ORDER_DATA
                else "pointwise_forecast"
                if HYPOTHESES
                else "extended_exports"
                if EXTENDED
                else "blind_exports"
                if BLIND_EXPORTS
                else "contention"
                if CONTENTION
                else "parallel",
            },
        )
    else:
        download(
            f"https://codeload.github.com/nayanananto/forkos/zip/{REV}",
            tmp / "source.zip",
            ARCHIVE,
        )
    with zipfile.ZipFile(tmp / "source.zip") as z:
        z.extractall(tmp)
    project = next(d for d in tmp.glob("*-" + REV) if d.is_dir())
    e.update(UV_PYTHON_INSTALL_DIR=str(tmp / "py"), UV_CACHE_DIR=str(tmp / "cache"))
    run("uv", "venv", "--python", "3.12", tmp / "venv", env=e, timeout=180)
    py = tmp / "venv/bin/python"
    run(
        "uv",
        "pip",
        "install",
        "-q",
        "--python",
        py,
        "-r",
        project / "requirements.txt",
        "asyncpg==0.32.0",
        "aiohttp==3.14.5",
        "imageio-ffmpeg==0.6.0",
        env=e,
        timeout=200,
    )
    run(
        "uv",
        "pip",
        "freeze",
        "--python",
        py,
        env=e,
        stdout=(OUT / "versions.txt").open("w"),
    )
    note("Installing pinned Ollama with CUDA libraries")
    download(
        "https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-linux-amd64.tar.zst",
        tmp / "runtime.tar.zst",
        OLLAMA,
    )
    run(
        "tar",
        "--zstd",
        "-xf",
        tmp / "runtime.tar.zst",
        "-C",
        tmp,
        "--exclude=*/vulkan*",
    )
    return project, py


def prepare_model(ollama, env):
    for _ in range(60):
        try:
            write(OUT / "ollama-version.json", get_json("version"))
            break
        except OSError:
            time.sleep(1)
    else:
        raise RuntimeError("Ollama startup failed")
    note("Pulling Qwen3 14B")
    for _ in range(3):
        r = sp.run(
            [ollama, "pull", MODEL],
            env=env,
            check=False,
            capture_output=True,
            timeout=630,
        )
        if r.returncode == 0:
            break
        note(r.stderr[-240:].decode("utf8", "replace").split("?")[0])
        time.sleep(4)
    models = get_json("tags")
    if not any(m["digest"] == DIGEST for m in models["models"]):
        raise RuntimeError("Missing pinned model digest")
    if get_json("ps")["models"]:
        raise RuntimeError("Unexpected preloaded model")
    start = time.perf_counter()
    reply = get_json(
        "generate",
        {
            "model": MODEL,
            "keep_alive": "30m",
            "options": {"num_ctx": 4096 if CONTENTION else 8192},
        },
    )
    elapsed = time.perf_counter() - start
    write(
        OUT / "activation.json",
        {
            "model": MODEL,
            "digest": DIGEST,
            "first_activation_s": elapsed,
            "response": reply,
        },
    )
    note(f"Model activation {elapsed:.3f}s")
    check_gpu(OUT / "initial-device.json")
    return models, reply


def check_gpu(path):
    data = get_json("ps")
    write(path, data)
    item = next((m for m in data["models"] if m["digest"] == DIGEST), None)
    if item is None:
        raise RuntimeError("Qwen unloaded during benchmark")
    note(f"GPU model bytes {item['size_vram']} of {item['size']}")
    if item["size_vram"] <= 0 or item["size_vram"] < item["size"] * 0.95:
        raise RuntimeError("GPU offload below 95 percent")


def experiment(tmp, project, py, home, models, reply):
    import pwd

    user = pwd.getpwnam("nobody")
    os.chown(home, user.pw_uid, user.pw_gid)
    settings = {
        "user": user.pw_uid,
        "group": user.pw_gid,
        "extra_groups": [],
        "start_new_session": True,
    }
    if EXTENDED:
        note("Warming generation without any task data")
        probe = get_json(
            "generate",
            {
                "model": MODEL,
                "prompt": "Reply with OK.",
                "stream": False,
                "think": False,
                "keep_alive": "30m",
                "options": {
                    "num_ctx": 4096,
                    "num_thread": 4,
                    "num_predict": 4,
                    "temperature": 0,
                },
            },
        )
        write(OUT / "generation-probe.json", probe)
        check_gpu(OUT / "warmed-device.json")
    for n in (1, 2, 3):
        note(f"Starting repeat {n}")
        folder = tmp / f"run-{n}"
        folder.mkdir()
        result = folder / "results"
        result.mkdir()
        os.chown(result, user.pw_uid, user.pw_gid)
        for name in ("forkos", "benchmarks", "web"):
            (folder / name).symlink_to(project / name, target_is_directory=True)
        # MCP resolves the project root, so the worker can also start from there.
        env = {
            "PATH": f"{py.parent}:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(home),
            "LANG": "C.UTF-8",
            "USER": user.pw_name,
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "FORKOS_LONG_REVIEW": "1",
            "FORKOS_PARALLEL": "1" if BUNDLE else "0",
            "FORKOS_MODEL_TIMINGS": "results/inference.ndjson",
            "FORKOS_LIVE_LIGHT": "0",
        }
        args = {"env": env, "cwd": folder, **settings}
        (result / "revision.txt").write_text(REV)
        write(result / "models.json", models)
        write(result / "warmup.json", reply)
        if CONTENTION:
            env["FORKOS_BENCHMARK_RESIDENT"] = "1"
            if ORDER_DATA:
                note("Replaying selections without the workload")
                (folder / "reviews.json").write_bytes(
                    base64.b64decode(ORDER_DATA, validate=True)
                )
                try:
                    run(py, "-m", "benchmarks.selection_probe", timeout=690, **args)
                    check_gpu(result / "device_after.json")
                finally:
                    shutil.copytree(result, OUT / "order-check")
                return
            if CONTROLLED:
                env["FORKOS_CONTROLLED"] = "1"
            if HYPOTHESES:
                env["FORKOS_HYPOTHESES"] = "1"
            if EXTENDED:
                env["FORKOS_LONG_EXPORTS"] = "1"
            try:
                module = (
                    "benchmarks.blind_exports"
                    if BLIND_EXPORTS
                    else "benchmarks.contention"
                )
                run(py, "-m", module, str(n), timeout=990, **args)
                check_gpu(result / "device_after.json")
                if HYPOTHESES and n == 3:
                    note("Live work complete. Scoring frozen hypotheses in both orders")
                    if PRIOR_INPUTS:
                        (folder / "prior.json").write_bytes(
                            base64.b64decode(PRIOR_INPUTS, validate=True)
                        )
                    env["FORKOS_MODEL_TIMINGS"] = "results/probe.ndjson"
                    run(py, "-m", "benchmarks.point_probe", timeout=950, **args)
                    check_gpu(result / "device_after_probe.json")
                if CONTROLLED and n == 3:
                    note("Replaying anonymous measurements in both orders")
                    env["FORKOS_MODEL_TIMINGS"] = "results/probe.ndjson"
                    run(py, "-m", "benchmarks.measured_probe", timeout=680, **args)
                    check_gpu(result / "device_after_probe.json")
                if EXTENDED and not (HYPOTHESES or CONTROLLED) and n == 3:
                    note("Blind sessions ended. Checking one factor without inference")
                    run(py, "-m", "benchmarks.export_check", timeout=210, **args)
            finally:
                shutil.copytree(result, OUT / f"live-{n}")
            continue
        with (tmp / f"server-{n}.log").open("w") as log:
            server = sp.Popen(
                [py, "-m", "forkos.director", "--model", MODEL, "--logs", "results"],
                stdout=log,
                stderr=sp.STDOUT,
                **args,
            )
            try:
                run(py, "-m", "benchmarks.live_canary", timeout=1300, **args)
                check_gpu(result / "device_after_canary.json")
                main = result / "main"
                main.mkdir()
                for f in result.glob("*.jsonl"):
                    f.rename(main / f.name)
                run(
                    py,
                    "-m",
                    "benchmarks.live_pair",
                    *(["--reverse"] if n == 2 else []),
                    timeout=850,
                    **args,
                )
                check_gpu(result / "device_after_pair.json")
            finally:
                stop(server)
                shutil.copytree(result, OUT / f"live-{n}")
                if not (result / "paired.json").exists():
                    note((tmp / f"server-{n}.log").read_text(errors="replace")[-1600:])
    if CONTENTION:
        return
    note("Verifying raw traces")
    run(
        py,
        "-m",
        "benchmarks.live_report",
        OUT,
        "--output",
        OUT / "summary.json",
        cwd=project,
    )
    run(py, "-m", "benchmarks.audit_checks", OUT, cwd=project)


def main():
    if not OUT.is_dir() or os.getuid() != 0 or not shutil.which("nvidia-smi"):
        raise RuntimeError("Expected a disposable Kaggle Linux GPU environment")
    for name, cmd in [
        ("hardware", ["nvidia-smi"]),
        ("cpu", ["lscpu"]),
        ("memory", ["free", "-m"]),
    ]:
        run(*cmd, stdout=(OUT / f"{name}.txt").open("w"))
    with tempfile.TemporaryDirectory(prefix="forkos-test-") as temp:
        tmp = Path(temp)
        tmp.chmod(0o755)
        home = tmp / "home"
        home.mkdir()
        project, py = setup(tmp, home)
        ollama = tmp / "bin/ollama"
        env = dict(
            os.environ,
            CUDA_VISIBLE_DEVICES="0",
            OLLAMA_HOST="127.0.0.1:11434",
            OLLAMA_NUM_PARALLEL="1",
            OLLAMA_NO_CLOUD="1",
            OLLAMA_MODELS=str(tmp / "models"),
        )
        with (tmp / "service.txt").open("w") as log:
            proc = sp.Popen(
                [ollama, "serve"],
                env=env,
                stdout=log,
                stderr=sp.STDOUT,
                start_new_session=True,
            )
            finished = threading.Event()
            watcher = threading.Thread(target=monitor, args=(finished,), daemon=True)
            watcher.start()
            try:
                models, reply = prepare_model(ollama, env)
                experiment(tmp, project, py, home, models, reply)
            finally:
                finished.set()
                watcher.join(timeout=10)
                stop(proc)
                lines = (tmp / "service.txt").read_text(errors="replace").splitlines()
                summary = [
                    line
                    for line in lines
                    if "offload" in line.lower()
                    or "layers.model" in line
                    or "inference compute" in line
                ]
                (OUT / "offload.txt").write_text("\n".join(summary))
                note(str(summary[-3:])[:550])
    note("Finished")


if __name__ == "__main__":
    main()
