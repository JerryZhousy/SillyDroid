from __future__ import annotations

import json
import os
import pathlib
import shutil
import stat
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent

EXPORT_DATA_SCRIPT = SCRIPTS_DIR / "export-tavern-data.sh"
RUNTIME_IMAGE_SCRIPT = SCRIPTS_DIR / "build-tavern-android-runtime-image.sh"
PUBLISH_SCRIPT = SCRIPTS_DIR / "publish-sillydroid-site-release-state.sh"
ROOTFS_SYNC_SCRIPT = SCRIPTS_DIR / "sync-android-rootfs.sh"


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


@pytest.mark.parametrize("option", ["--output-dir", "--install-root"])
def test_export_tavern_data_rejects_missing_option_value(option: str) -> None:
    completed = subprocess.run(
        [find_bash(), EXPORT_DATA_SCRIPT.as_posix(), option],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


@pytest.mark.parametrize("option", ["--output-dir", "--install-root"])
def test_export_tavern_data_does_not_swallow_following_option(option: str) -> None:
    completed = subprocess.run(
        [find_bash(), EXPORT_DATA_SCRIPT.as_posix(), option, "--output-dir", "x"],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


@pytest.mark.parametrize(
    "option",
    ["--runtime-rid", "--output", "--artifact-name", "--metadata-out"],
)
def test_runtime_image_rejects_missing_option_value(option: str) -> None:
    completed = subprocess.run(
        [find_bash(), RUNTIME_IMAGE_SCRIPT.as_posix(), option],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


@pytest.mark.parametrize(
    "option",
    ["--runtime-rid", "--output", "--artifact-name", "--metadata-out"],
)
def test_runtime_image_does_not_swallow_following_option(option: str) -> None:
    completed = subprocess.run(
        [find_bash(), RUNTIME_IMAGE_SCRIPT.as_posix(), option, "--metadata-out", "x"],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


def test_publish_script_skips_release_with_invalid_metadata(tmp_path: pathlib.Path) -> None:
    bad_metadata = {
        "build_type": "release",
        "version_name": "2.0.0+tavern.1.20.0",
        "host_version": "2.0.0",
        "upstream_version": "1.20.0",
        "apk_asset_name": "app-v2.apk",
        "apk_sha256": "not-a-sha256",
        "apk_size_bytes": 456,
    }
    good_metadata = {
        "build_type": "release",
        "version_name": "1.0.0+tavern.1.19.0",
        "host_version": "1.0.0",
        "upstream_version": "1.19.0",
        "apk_asset_name": "app-v1.apk",
        "apk_sha256": "b" * 64,
        "apk_size_bytes": 123,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/bad.json":
                body = json.dumps(bad_metadata).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/good.json":
                body = json.dumps(good_metadata).encode("utf-8")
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
        releases_page = [
            {
                "tag_name": "v2.0.0",
                "name": "v2",
                "html_url": "https://example.invalid/releases/v2",
                "published_at": "2026-01-02T00:00:00Z",
                "draft": False,
                "prerelease": False,
                "body": "notes v2\n\n## SillyDroid Android APK\nmeta\n",
                "assets": [
                    {"name": "app.update.json", "browser_download_url": f"{base_url}/bad.json"},
                    {"name": "app-v2.apk", "browser_download_url": "https://example.invalid/app-v2.apk"},
                ],
            },
            {
                "tag_name": "v1.0.0",
                "name": "v1",
                "html_url": "https://example.invalid/releases/v1",
                "published_at": "2026-01-01T00:00:00Z",
                "draft": False,
                "prerelease": False,
                "body": "notes v1\n\n## SillyDroid Android APK\nmeta\n",
                "assets": [
                    {"name": "app.update.json", "browser_download_url": f"{base_url}/good.json"},
                    {"name": "app-v1.apk", "browser_download_url": "https://example.invalid/app-v1.apk"},
                ],
            },
        ]
        page_file = tmp_path / "releases-page-1.json"
        page_file.write_text(json.dumps(releases_page), encoding="utf-8")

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

        completed = subprocess.run(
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

        assert completed.returncode == 0, completed.stderr
        state = json.loads(output_path.read_text(encoding="utf-8"))
        assert state["status"]["code"] == "ready"
        assert state["release"]["tag"] == "v1.0.0"
        assert state["release"]["versionName"] == "1.0.0+tavern.1.19.0"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_sync_rootfs_copies_versioned_needed_library_from_unversioned_source(
    tmp_path: pathlib.Path,
) -> None:
    workspace = make_script_workspace(
        tmp_path,
        "sync-android-rootfs.sh",
        "android-build-common.sh",
    )
    script_text = (workspace / "scripts" / "sync-android-rootfs.sh").read_text(
        encoding="utf-8"
    )
    marker = "# rootfs 的大文件缓存默认落在"
    assert marker in script_text
    prefix_script = workspace / "scripts" / "rootfs-functions-only.sh"
    prefix_script.write_text(script_text.split(marker, 1)[0], encoding="utf-8")

    source_root = tmp_path / "host-usr"
    (source_root / "lib").mkdir(parents=True)
    (source_root / "lib" / "libfoo.so").write_bytes(b"fake-library")
    destination_root = tmp_path / "jni"
    destination_root.mkdir()

    completed = subprocess.run(
        [
            find_bash(),
            "-c",
            'set -euo pipefail; prefix="$1"; source_root="$2"; destination_root="$3"; set --; source "$prefix"; copy_termux_host_library_for_jni "$source_root" "$destination_root" "libfoo.so.1"',
            "bash",
            prefix_script.as_posix(),
            source_root.as_posix(),
            destination_root.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(workspace),
        env=isolated_tmp_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    copied = destination_root / "libfoo.so"
    assert copied.is_file()
    assert copied.read_bytes() == b"fake-library"
