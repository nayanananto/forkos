"""Set up the portable Godot TPS workload on Windows x64."""
import hashlib
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
LAB = HERE.parent / ".forkos"
ENGINE = LAB / "godot"
DEMO = LAB / "tps-demo"
EXE = ENGINE / "Godot_v4.7-stable_win64.exe"
URL = "https://downloads.godotengine.org/?version=4.7&flavor=stable&slug=win64.exe.zip&platform=windows.64"
SHA512 = ("41645a908eb3181d6f2d1201ed7b6d6f095f6a23aaed8903d5d255277cc8d142"
          "814f3e6817f865b3cac142c39b8aff99280091d3bbdaa301517730b3ba0522b9")


def setup():
    ENGINE.mkdir(exist_ok=True, parents=True)
    archive = ENGINE / "engine.zip"
    if not archive.exists():
        subprocess.run(["curl.exe", "-fL", "--retry", "2", URL, "-o", str(archive)], check=True)
    digest = hashlib.sha512()
    with archive.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != SHA512:
        raise SystemExit("Unexpected checksum for the Godot 4.7 archive.")
    if not EXE.exists():
        with ZipFile(archive) as zipfile:
            zipfile.extractall(ENGINE)
    if not DEMO.exists():
        subprocess.run(["git", "clone", "--depth", "1", "https://github.com/godotengine/tps-demo.git",
                        str(DEMO)], check=True)
    if not (DEMO / "project.godot").exists():
        raise SystemExit("Incomplete TPS checkout.")
    for name in ("forkos_lab.gd", "forkos_lab.tscn"):
        shutil.copyfile(HERE / name, DEMO / name)
    print("Importing TPS into the local Godot cache…", flush=True)
    with (ENGINE / "import.log").open("wb") as output:
        subprocess.run([str(EXE), "--headless", "--path", str(DEMO), "--rendering-method", "gl_compatibility",
                        "--import"], stdout=output, stderr=subprocess.STDOUT, check=True)
    print("Import finished. See .forkos/godot/import.log.")


if __name__ == "__main__":
    setup()
