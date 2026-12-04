"""Create explicit, non-overwriting offline collection sessions."""
import json
import re
from pathlib import Path


def session_path(root, device, commit, session):
    for part in (device, commit, session):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", part):
            raise ValueError("session components must contain only letters, digits, _ or -")
    return Path(root) / "sessions" / device / commit / session


async def collect_session(adapter, root, device, commit, session, seconds=5):
    path = session_path(root, device, commit, session)
    path.mkdir(parents=True, exist_ok=False)
    manifest = {"device": device, "commit": commit, "session": session,
                "hardware_validation": "not validated", "status": "collecting"}
    manifest_path = path / "manifest.json"
    def write_manifest():
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    write_manifest()
    try:
        await adapter.collect(device, path, seconds)
    except Exception:
        manifest["status"] = "failed"
        write_manifest()
        raise
    manifest["status"] = "collected"
    write_manifest()
    return path
