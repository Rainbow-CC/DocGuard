"""Start the local ADK Web inspector with DocGuard's session database."""

import subprocess
import sys

from docguard.settings import PROJECT_ROOT, Settings


def main() -> int:
    settings = Settings.from_environment()
    settings.adk_session_db.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "google.adk.cli",
        "web",
        "--host",
        "127.0.0.1",
        "--port",
        str(settings.adk_web_port),
        "--session_service_uri",
        f"sqlite:///{settings.adk_session_db.as_posix()}",
        "--artifact_service_uri",
        "memory://",
        "--no-reload",
        str(PROJECT_ROOT / "adk_agents"),
    ]
    try:
        return subprocess.run(command, cwd=PROJECT_ROOT, check=False).returncode
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
