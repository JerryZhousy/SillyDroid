from __future__ import annotations

import io
import json
import os
import pathlib
import shutil
import stat
import subprocess
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent

DEPENDENCY_PACKS_SCRIPT = SCRIPTS_DIR / "build-tavern-dependency-packs.sh"
SYNC_BOOTSTRAP_SCRIPT = SCRIPTS_DIR / "sync-tavern-android-bootstrap.sh"
APK_SCRIPT = SCRIPTS_DIR / "build-tavern-android-apk.sh"
ROOTFS_SYNC_SCRIPT = SCRIPTS_DIR / "sync-android-rootfs.sh"
PUBLISH_SCRIPT = SCRIPTS_DIR / "publish-sillydroid-site-release-state.sh"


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


@pytest.mark.parametrize(
    ("script_name", "option"),
    [
        ("build-tavern-dependency-packs.sh", "--runtime-rid"),
        ("build-tavern-dependency-packs.sh", "--target-root"),
        ("build-tavern-dependency-packs.sh", "--working-root"),
        ("build-tavern-dependency-packs.sh", "--include"),
        ("sync-tavern-android-bootstrap.sh", "--tag"),
        ("sync-tavern-android-bootstrap.sh", "--patch-set"),
        ("sync-tavern-android-bootstrap.sh", "--runtime-rid"),
        ("sync-tavern-android-bootstrap.sh", "--target-root"),
        ("sync-tavern-android-bootstrap.sh", "--working-root"),
        ("build-tavern-android-apk.sh", "--runtime-rid"),
        ("build-tavern-android-apk.sh", "--build-type"),
        ("build-tavern-android-apk.sh", "--runtime-image"),
        ("build-tavern-android-apk.sh", "--server-source"),
        ("build-tavern-android-apk.sh", "--tag"),
        ("build-tavern-android-apk.sh", "--dependency-packs"),
        ("sync-android-rootfs.sh", "--target-root"),
    ],
)
def test_remaining_scripts_reject_missing_option_value(script_name: str, option: str) -> None:
    completed = subprocess.run(
        [find_bash(), (SCRIPTS_DIR / script_name).as_posix(), option],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


@pytest.mark.parametrize(
    ("script_name", "option", "following_args"),
    [
        ("build-tavern-dependency-packs.sh", "--include", ["--runtime-rid", "linux-arm64"]),
        ("sync-tavern-android-bootstrap.sh", "--tag", ["--runtime-rid", "linux-arm64"]),
        ("build-tavern-android-apk.sh", "--tag", ["--build-type", "debug"]),
        ("sync-android-rootfs.sh", "--target-root", ["--help"]),
    ],
)
def test_remaining_scripts_do_not_swallow_following_option(
    script_name: str, option: str, following_args: list[str]
) -> None:
    completed = subprocess.run(
        [find_bash(), (SCRIPTS_DIR / script_name).as_posix(), option, *following_args],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


def test_sync_rootfs_config_with_utf8_bom_is_respected(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(
        tmp_path,
        "sync-android-rootfs.sh",
        "android-build-common.sh",
    )
    script_text = (workspace / "scripts" / "sync-android-rootfs.sh").read_text(encoding="utf-8")
    marker = "# rootfs 的大文件缓存默认落在"
    assert marker in script_text
    prefix_script = workspace / "scripts" / "rootfs-functions-only.sh"
    prefix_script.write_text(script_text.split(marker, 1)[0], encoding="utf-8")

    config = {"build": {"termuxPackages": ["jq", "curl", "jq"]}}
    (workspace / "sillydroid-build-config.json").write_text(
        json.dumps(config), encoding="utf-8-sig"
    )

    completed = subprocess.run(
        [
            find_bash(),
            "-c",
            'set -euo pipefail; prefix="$1"; set --; source "$prefix"; read_termux_packages_from_config',
            "bash",
            prefix_script.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(workspace),
        env=isolated_tmp_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["jq", "curl"]


def test_apk_config_with_utf8_bom_is_respected(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(
        tmp_path,
        "build-tavern-android-apk.sh",
        "android-build-common.sh",
        "read-sillydroid-build-config.py",
    )
    script_text = (workspace / "scripts" / "build-tavern-android-apk.sh").read_text(
        encoding="utf-8"
    )
    marker = 'if [[ -z "$build_type" || "$build_type" == \'auto\' ]]; then\n    build_type="$configured_build_type"'
    assert script_text.count(marker) == 1
    prefix_script = workspace / "scripts" / "apk-functions-only.sh"
    prefix_script.write_text(script_text.split(marker, 1)[0], encoding="utf-8")

    config = {
        "build": {
            "termuxPackages": ["jq"],
            "includeDependencyPacks": ["git"],
        }
    }
    (workspace / "sillydroid-build-config.json").write_text(
        json.dumps(config), encoding="utf-8-sig"
    )

    completed = subprocess.run(
        [
            find_bash(),
            "-c",
            (
                'set -euo pipefail; prefix="$1"; set --; source "$prefix"; '
                "read_termux_packages_from_config; "
                "printf '%s\\n' '---'; "
                "read_dependency_packs_from_config"
            ),
            "bash",
            prefix_script.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(workspace),
        env=isolated_tmp_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    termux_packages, dependency_packs = completed.stdout.split("---\n", 1)
    assert termux_packages.splitlines() == ["jq"]
    assert dependency_packs.splitlines() == ["git"]


def test_extract_fallback_honors_strip_components(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(tmp_path, "android-build-common.sh")
    archive = tmp_path / "node-runtime.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        for name, data in (
            ("node-v25.2.1-linux-arm64/bin/node", b"fake-node"),
            ("node-v25.2.1-linux-arm64/lib/data.txt", b"data"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            handle.addfile(info, io.BytesIO(data))

    destination = tmp_path / "out"
    completed = subprocess.run(
        [
            find_bash(),
            "-c",
            'set -euo pipefail; source "$1"; sillydroid_extract_archive_with_progress "$2" "$3" node-runtime 1',
            "bash",
            (workspace / "scripts" / "android-build-common.sh").as_posix(),
            archive.name,
            "out",
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=isolated_tmp_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    assert (destination / "bin" / "node").read_bytes() == b"fake-node"
    assert (destination / "lib" / "data.txt").read_bytes() == b"data"
    assert not (destination / "node-v25.2.1-linux-arm64").exists()


def test_publish_script_skips_release_with_boolean_apk_size(tmp_path: pathlib.Path) -> None:
    bad_metadata = {
        "build_type": "release",
        "version_name": "2.0.0+tavern.1.20.0",
        "host_version": "2.0.0",
        "upstream_version": "1.20.0",
        "apk_asset_name": "app-v2.apk",
        "apk_sha256": "a" * 64,
        "apk_size_bytes": True,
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
        assert state["release"]["apk"]["sizeBytes"] == 123
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
