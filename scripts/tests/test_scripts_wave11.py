from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import shutil
import stat
import subprocess
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent

PUBLISH_SCRIPT = SCRIPTS_DIR / "publish-sillydroid-site-release-state.sh"
BUILD_LOCAL_SCRIPT = SCRIPTS_DIR / "build-tavern-android-local.sh"


def find_bash() -> str:
    bash = shutil.which("bash")
    if bash:
        return bash
    for candidate in (
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ):
        if pathlib.Path(candidate).is_file():
            return candidate
    raise RuntimeError("bash is required to run shell script tests")


def offline_env() -> Dict[str, str]:
    env = os.environ.copy()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[key] = "http://127.0.0.1:1"
    for key in ("NO_PROXY", "no_proxy"):
        env[key] = ""
    return env


def isolated_tmp_env(tmp_path: pathlib.Path) -> Dict[str, str]:
    env = offline_env()
    tmp_dir = tmp_path / "tmp"
    tmp_dir.mkdir(exist_ok=True)
    for key in ("TMPDIR", "TMP", "TEMP"):
        env[key] = tmp_dir.as_posix()
    return env


def make_script_workspace(tmp_path: pathlib.Path, *script_names: str) -> pathlib.Path:
    workspace = tmp_path / "workspace"
    scripts = workspace / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in script_names:
        shutil.copy2(SCRIPTS_DIR / name, scripts / name)
    return workspace


def write_executable(path: pathlib.Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def git_run(repo: pathlib.Path, *args: str) -> str:
    completed = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "core.autocrlf=false",
            "-c",
            "user.name=Wave11 Test",
            "-c",
            "user.email=wave11@example.invalid",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return completed.stdout


def test_sync_bootstrap_applies_dependent_patch_series(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(
        tmp_path,
        "sync-tavern-android-bootstrap.sh",
        "android-build-common.sh",
        "read-sillydroid-build-config.py",
        "extract-with-progress.py",
    )
    config = {
        "build": {
            "tavernVersion": "1.19.0",
            "tavernSourcePatches": {
                "enabled": True,
                "setId": "wave11-dependent-set",
                "baseTag": "1.19.0",
                "path": "patches/tavern/1.19.0",
                "required": False,
            },
        }
    }
    (workspace / "sillydroid-build-config.json").write_text(
        json.dumps(config), encoding="utf-8"
    )

    patch_repo = tmp_path / "patch-repo"
    patch_repo.mkdir()
    git_run(patch_repo, "init", "-q")
    base_text = "a\nb\nc\nd\ne\n"
    one_text = base_text + "f\n"
    two_text = base_text + "F\n"
    (patch_repo / "a.txt").write_text(base_text, encoding="utf-8", newline="\n")
    git_run(patch_repo, "add", "a.txt")
    git_run(patch_repo, "commit", "-qm", "base")
    base_commit = git_run(patch_repo, "rev-parse", "HEAD").strip()

    (patch_repo / "a.txt").write_text(one_text, encoding="utf-8", newline="\n")
    git_run(patch_repo, "add", "a.txt")
    git_run(patch_repo, "commit", "-qm", "one")
    one_commit = git_run(patch_repo, "rev-parse", "HEAD").strip()

    (patch_repo / "a.txt").write_text(two_text, encoding="utf-8", newline="\n")
    git_run(patch_repo, "add", "a.txt")
    git_run(patch_repo, "commit", "-qm", "two")
    two_commit = git_run(patch_repo, "rev-parse", "HEAD").strip()

    patch_one = git_run(patch_repo, "diff", base_commit, one_commit)
    patch_two = git_run(patch_repo, "diff", one_commit, two_commit)
    assert "-f" in patch_two and "+F" in patch_two

    patch_dir = workspace / "patches" / "tavern" / "1.19.0"
    patch_dir.mkdir(parents=True)
    (patch_dir / "0001-add-line.patch").write_text(patch_one, encoding="utf-8", newline="\n")
    (patch_dir / "0002-change-line.patch").write_text(patch_two, encoding="utf-8", newline="\n")
    digest = hashlib.sha256()
    for patch_file in sorted(patch_dir.glob("*.patch")):
        digest.update(patch_file.read_bytes())
    (patch_dir / "series.json").write_text(
        json.dumps(
            {
                "sourceRepo": "example/repo",
                "sourceHead": "1111111111111111111111111111111111111111",
                "patchCount": 2,
                "seriesSha256": digest.hexdigest(),
            }
        ),
        encoding="utf-8",
    )

    working_root = tmp_path / "work"
    downloads = working_root / "downloads"
    downloads.mkdir(parents=True)
    archive_path = downloads / "sillytavern-1.19.0.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        for name, data in (
            ("SillyTavern-1.19.0/package.json", b'{"name":"tavern"}\n'),
            ("SillyTavern-1.19.0/a.txt", base_text.encode("utf-8")),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))

    fake_bin = tmp_path / "bin"
    write_executable(
        fake_bin / "node",
        """#!/bin/sh
for arg in "$@"; do
    case "$arg" in
        *process.versions.node*) echo 25; exit 0 ;;
    esac
done
case "$1" in
    -p) echo "^2.0.0"; exit 0 ;;
    --version) echo "v25.0.0"; exit 0 ;;
esac
exit 0
""",
    )
    write_executable(
        fake_bin / "npm",
        """#!/bin/sh
mkdir -p node_modules/command-exists
exit 0
""",
    )

    fake_jdk = tmp_path / "jdk"
    write_executable(fake_jdk / "bin" / "java", "#!/bin/sh\nexit 0\n")
    write_executable(
        fake_jdk / "bin" / "jar",
        """#!/bin/sh
out=""
prev=""
for arg in "$@"; do
    if [ "$prev" = "--file" ]; then
        out="$arg"
    fi
    prev="$arg"
done
if [ -n "$out" ]; then
    mkdir -p "$(dirname "$out")"
    : > "$out"
fi
exit 0
""",
    )

    target_root = tmp_path / "target"
    env = isolated_tmp_env(tmp_path)
    env["PATH"] = fake_bin.as_posix() + os.pathsep + env.get("PATH", "")
    env["JAVA_HOME"] = fake_jdk.as_posix()
    env["XDG_CACHE_HOME"] = (tmp_path / "cache").as_posix()

    completed = subprocess.run(
        [
            find_bash(),
            (workspace / "scripts" / "sync-tavern-android-bootstrap.sh").as_posix(),
            "--tag",
            "1.19.0",
            "--target-root",
            target_root.as_posix(),
            "--working-root",
            working_root.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(workspace),
        env=env,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    manifest = json.loads(
        (target_root / "server-source-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["patches"]["applied"] is True, manifest["patches"]
    assert manifest["patches"]["skippedReason"] == ""
    payload_app = working_root / "source" / "SillyTavern-1.19.0" / "a.txt"
    assert payload_app.read_text(encoding="utf-8") == two_text
    assert list((tmp_path / "tmp").iterdir()) == []


def test_zip_fallback_honors_strip_components(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(tmp_path, "android-build-common.sh")
    archive = tmp_path / "node-runtime.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("node-v25.2.1-linux-arm64/bin/node", "fake-node")
        handle.writestr("node-v25.2.1-linux-arm64/lib/data.txt", "data")
        handle.writestr("top-level.txt", "should be stripped")

    destination = tmp_path / "out"
    completed = subprocess.run(
        [
            find_bash(),
            "-c",
            'set -euo pipefail; source "$1"; sillydroid_extract_archive_with_progress "$2" "$3" node-runtime 1',
            "bash",
            (workspace / "scripts" / "android-build-common.sh").as_posix(),
            archive.as_posix(),
            destination.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=isolated_tmp_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    assert (destination / "bin" / "node").read_text(encoding="utf-8") == "fake-node"
    assert (destination / "lib" / "data.txt").read_text(encoding="utf-8") == "data"
    assert not (destination / "node-v25.2.1-linux-arm64").exists()
    assert not (destination / "top-level.txt").exists()
    assert list((tmp_path / "tmp").iterdir()) == []


def run_publish_script(
    tmp_path: pathlib.Path,
    build_page: Callable[[str], list[object]],
) -> subprocess.CompletedProcess[str]:
    metadata = {
        "build_type": "release",
        "version_name": "1.0.0+tavern.1.19.0",
        "host_version": "1.0.0",
        "upstream_version": "1.19.0",
        "apk_asset_name": "app-v1.apk",
        "apk_sha256": "a" * 64,
        "apk_size_bytes": 123,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/meta.json":
                body = json.dumps(metadata).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        page_file = tmp_path / "releases-page-1.json"
        page_file.write_text(json.dumps(build_page(base_url)), encoding="utf-8")

        fake_bin = tmp_path / "bin"
        write_executable(
            fake_bin / "curl",
            """#!/bin/sh
out=""
url=""
prev=""
for arg in "$@"; do
    if [ "$prev" = "-o" ]; then
        out="$arg"
    fi
    prev="$arg"
    case "$arg" in
        https://api.github.com/*) url="$arg" ;;
    esac
done
case "$url" in
    *'&page=1') cp "$FAKE_PAGE1_FILE" "$out" ;;
    *) printf '[]' > "$out" ;;
esac
exit 0
""",
        )

        output_path = tmp_path / "site" / "latest-release.json"
        env = isolated_tmp_env(tmp_path)
        env["PATH"] = fake_bin.as_posix() + os.pathsep + env.get("PATH", "")
        env["FAKE_PAGE1_FILE"] = page_file.as_posix()
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"

        return subprocess.run(
            [
                find_bash(),
                PUBLISH_SCRIPT.as_posix(),
                "--repository",
                "owner/repo",
                "--event-action",
                "published",
                "--output",
                output_path.as_posix(),
            ],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_publish_script_ignores_non_object_release_entries(tmp_path: pathlib.Path) -> None:
    def build_page(base_url: str) -> list[object]:
        return [
            "not-a-release",
            {
                "tag_name": "v1.0.0",
                "name": "v1",
                "html_url": "https://example.invalid/releases/v1",
                "published_at": "2026-01-01T00:00:00Z",
                "draft": False,
                "prerelease": False,
                "body": "notes v1\n\n## SillyDroid Android APK\nmeta\n",
                "assets": [
                    {"name": "app.update.json", "browser_download_url": f"{base_url}/meta.json"},
                    {"name": "app-v1.apk", "browser_download_url": "https://example.invalid/app-v1.apk"},
                ],
            },
        ]

    completed = run_publish_script(tmp_path, build_page)
    assert completed.returncode == 0, completed.stderr
    state = json.loads((tmp_path / "site" / "latest-release.json").read_text(encoding="utf-8"))
    assert state["status"]["code"] == "ready"
    assert state["release"]["tag"] == "v1.0.0"


def test_publish_script_ignores_non_object_asset_entries(tmp_path: pathlib.Path) -> None:
    def build_page(base_url: str) -> list[object]:
        return [
            {
                "tag_name": "v1.0.0",
                "name": "v1",
                "html_url": "https://example.invalid/releases/v1",
                "published_at": "2026-01-01T00:00:00Z",
                "draft": False,
                "prerelease": False,
                "body": "notes v1\n\n## SillyDroid Android APK\nmeta\n",
                "assets": [
                    None,
                    {"name": "app.update.json", "browser_download_url": f"{base_url}/meta.json"},
                    {"name": "app-v1.apk", "browser_download_url": "https://example.invalid/app-v1.apk"},
                ],
            },
        ]

    completed = run_publish_script(tmp_path, build_page)
    assert completed.returncode == 0, completed.stderr
    state = json.loads((tmp_path / "site" / "latest-release.json").read_text(encoding="utf-8"))
    assert state["status"]["code"] == "ready"
    assert state["release"]["tag"] == "v1.0.0"


@pytest.mark.parametrize(
    ("option", "following_args"),
    [
        ("--tavern-tag", ["--help"]),
        ("--build-type", ["--runtime-rid", "linux-arm64"]),
        ("--runtime-rid", ["--help"]),
        ("--patch-set", ["--no-patches"]),
    ],
)
def test_local_script_does_not_swallow_following_option(
    option: str, following_args: list[str]
) -> None:
    completed = subprocess.run(
        [find_bash(), BUILD_LOCAL_SCRIPT.as_posix(), option, *following_args],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert "缺少取值" in completed.stderr
