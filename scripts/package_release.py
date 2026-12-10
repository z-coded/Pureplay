"""Build the PurePlay production package.

    python scripts/package_release.py            # lint, test and build first
    python scripts/package_release.py --no-checks

Creates release/pureplay-<version>.zip with:
  frontend/   the built web app (dist), Firebase hosting config, Firestore rules and indexes
  backend/    the Modal service and its modules (no tests, no legacy code)
  docs/       setup, filtering guide, release checklist and verification results
and a SHA-256 checksum next to it. Secrets (.env files, service-account keys) are never included.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND_FILES = ["modal_app.py", "cloud_api.py", "jobflow.py", "filtered_pipeline.py", "cut_media.py",
                 "speech_policy.py", "explain.py", "policy.py", "subtitles.py", "report_pdf.py",
                 "store.py", "digest.py", "local_app.py", "modal_filter_check.py", "run_inference.py"]
FRONTEND_FILES = ["firebase.json", "firestore.rules", "firestore.indexes.json", "vercel.json", ".env.example"]
DOCS = ["README.md", "docs/setup/CLOUD_DEPLOYMENT.md", "docs/setup/FILTERING_GUIDE.md",
        "docs/setup/LOCAL_MODAL_SETUP.md", "docs/setup/RELEASE.md", "docs/testing/FINAL_VERIFICATION.md",
        "docs/testing/E2E_RESULTS.json", "scripts/set_admin.py"]
FORBIDDEN = ("private_key", "BEGIN PRIVATE KEY")
MEDIA = {".mp4", ".webm", ".mkv", ".avi", ".mov", ".wav", ".mp3"}


def step(command, cwd):
    print("+", " ".join(command))
    subprocess.run(command, cwd=cwd, check=True, shell=sys.platform == "win32")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-checks", action="store_true")
    args = parser.parse_args()
    version = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))["version"]
    if not args.no_checks:
        step(["npm", "run", "lint"], FRONTEND)
        step(["npm", "test"], FRONTEND)
        step([sys.executable, "-m", "unittest", "backend.test_media_flow", "backend.test_cloud_api",
              "backend.test_cut_media", "backend.test_requirements"], ROOT)
    step(["npm", "run", "build"], FRONTEND)

    out = ROOT / "release"
    out.mkdir(exist_ok=True)
    archive = out / f"pureplay-{version}.zip"
    # Vite copies everything in public/ into dist. The app references no video files, so leftover
    # local outputs and demo clips there are never shipped.
    entries = [(path, Path("frontend/dist") / path.relative_to(FRONTEND / "dist"))
               for path in sorted((FRONTEND / "dist").rglob("*"))
               if path.is_file() and path.suffix.lower() not in MEDIA]
    entries += [(FRONTEND / name, Path("frontend") / name) for name in FRONTEND_FILES]
    entries += [(ROOT / "backend" / name, Path("backend") / name) for name in BACKEND_FILES]
    entries += [(ROOT / name, Path(name)) for name in DOCS]
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for source, name in entries:
            if not source.is_file():
                raise SystemExit(f"Missing release file: {source}")
            if source.name.startswith(".env") and source.name != ".env.example":
                raise SystemExit(f"Refusing to package a secret file: {source}")
            data = source.read_bytes()
            if source.suffix in (".py", ".json", ".md", ".js", ".html") and any(
                    marker.encode() in data for marker in FORBIDDEN):
                raise SystemExit(f"Possible private key in {source}")
            bundle.writestr(name.as_posix(), data)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (out / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    print(f"{archive} ({archive.stat().st_size / 1048576:.1f} MB, {len(entries)} files)\nsha256 {digest}")


if __name__ == "__main__":
    main()
