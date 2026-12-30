"""Run the README's install commands for this system, as a user would type them.

    python scripts/readme_install.py [powershell]

Takes the block under **Windows**, **Mac** or **Linux** in README.md and runs its lines in an
empty folder, with the system's own Python. The release's address is replaced by this checkout,
so a change is tested before it is released. The last line starts the app: it has to print its
address and answer there. On Windows the lines run in Command Prompt, or in PowerShell when
asked. Uses only the standard library; pip downloads pydantic.
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = re.compile(r"https://github\.com/openly7/profiler-client/archive/refs/tags/v[\d.]+\.tar\.gz")
SYSTEM = {"win32": "Windows", "darwin": "Mac"}.get(sys.platform, "Linux")


def commands(readme: str, system: str) -> list[str]:
    block = re.search(rf"^\*\*{system}\*\*[^\n]*\n\n```\n(.*?)```", readme, flags=re.MULTILINE | re.DOTALL)
    if block is None:
        raise SystemExit(f"README.md has no install block for {system}")
    return block.group(1).splitlines()


def shell(line: str) -> list[str] | str:
    if sys.platform != "win32":
        return ["sh", "-c", f"exec {line}"]
    return ["powershell", "-NoProfile", "-Command", f"{line}; exit $LASTEXITCODE"] if "powershell" in sys.argv[1:] else f"cmd /c {line}"


def main() -> None:
    *install, start = commands((ROOT / "README.md").read_text(encoding="utf-8"), SYSTEM)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for line in install:
            line = RELEASE.sub(lambda _: str(ROOT), line)
            print(f"$ {line}", flush=True)
            subprocess.run(shell(line), cwd=folder, check=True)
        print(f"$ {start} --no-browser", flush=True)
        app = subprocess.Popen(shell(f"{start} --no-browser"), cwd=folder, stdout=subprocess.PIPE, text=True)
        try:
            for said in app.stdout:
                print(said, end="", flush=True)
                if address := re.search(r"http://127\.0\.0\.1:\d+/\S*", said):
                    with urllib.request.urlopen(address.group(0).split("?")[0] + "x", timeout=30) as _:
                        pass
        except urllib.error.HTTPError as refused:
            assert refused.code == 403, refused  # it answers, and only to the address it printed
            print(f"{SYSTEM}: installed, and the app answers")
        else:
            raise SystemExit("the app ended without an address")
        finally:
            if sys.platform == "win32":  # the shell's child too
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(app.pid)], check=False, capture_output=True)
            app.kill()
            app.wait()


if __name__ == "__main__":
    main()
