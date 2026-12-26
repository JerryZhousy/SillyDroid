from __future__ import annotations

import gzip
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
from typing import Dict

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent

EXPORT_DATA_SCRIPT = SCRIPTS_DIR / "export-tavern-data.sh"
DEPENDENCY_PACKS_SCRIPT = SCRIPTS_DIR / "build-tavern-dependency-packs.sh"
PUBLISH_SCRIPT = SCRIPTS_DIR / "publish-sillydroid-site-release-state.sh"
EXPORT_PATCHES_SCRIPT = SCRIPTS_DIR / "export-tavern-upstream-patches.sh"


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


def test_export_tavern_data_cleans_temp_directory_after_success(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(tmp_path, "export-tavern-data.sh")
    install_root = tmp_path / "tavern"
    (install_root / "data").mkdir(parents=True)
    (install_root / "plugins").mkdir()
    (install_root / "public").mkdir()
    (install_root / "package.json").write_text('{"name":"tavern"}\n', encoding="utf-8")
    (install_root / "start.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (install_root / "config.yaml").write_text("listen: true\n", encoding="utf-8")
    (install_root / "data" / "chat.jsonl").write_text("{}\n", encoding="utf-8")

    fake_bin = tmp_path / "bin"
    write_executable(
        fake_bin / "zip",
        """#!/bin/sh
out=""
for arg in "$@"; do
    case "$arg" in
        -*) ;;
        *)
            out="$arg"
            break
            ;;
    esac
done
if [ -n "$out" ]; then
    mkdir -p "$(dirname "$out")"
    printf 'PK' > "$out"
fi
exit 0
""",
    )

    output_dir = tmp_path / "out"
    env = isolated_tmp_env(tmp_path)
    env["PATH"] = fake_bin.as_posix() + os.pathsep + env.get("PATH", "")
    env["NO_COLOR"] = "1"

    completed = subprocess.run(
        [
            find_bash(),
            (workspace / "scripts" / "export-tavern-data.sh").as_posix(),
            "--install-root",
            install_root.as_posix(),
            "--output-dir",
            output_dir.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(workspace),
        env=env,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    assert list(output_dir.glob("sillytavern-termux-backup-*.zip"))
    leaked = list((tmp_path / "tmp").iterdir())
    assert leaked == [], f"temporary export directory leaked: {leaked}"


def test_dependency_packs_git_manifest_matches_archive_after_dedup(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(
        tmp_path,
        "build-tavern-dependency-packs.sh",
        "android-build-common.sh",
        "extract-with-progress.py",
    )
    fake_bin = tmp_path / "bin"
    fake_jdk = tmp_path / "jdk"

    data_tar = tmp_path / "data.tar.gz"
    with tarfile.open(data_tar, "w:gz") as archive:
        def add_file(name: str, data: bytes, mode: int) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            archive.addfile(info, io.BytesIO(data))

        add_file("usr/bin/git", b"git-main", 0o755)
        add_file("usr/lib/git-core/git-remote-http", b"identical-helper", 0o755)
        add_file("usr/lib/git-core/git-remote-https", b"identical-helper", 0o755)
        add_file("usr/lib/aarch64-linux-gnu/libc.so.6", b"libc", 0o644)

    write_executable(
        fake_bin / "ar",
        """#!/bin/sh
if [ "$1" = "x" ]; then
    cp "$FAKE_DEB_DATA_TAR" ./data.tar.gz
fi
exit 0
""",
    )
    write_executable(fake_jdk / "bin" / "java", "#!/bin/sh\nexit 0\n")
    write_executable(
        fake_jdk / "bin" / "jar",
        """#!/bin/sh
out=""
root=""
prev=""
for arg in "$@"; do
    if [ "$prev" = "--file" ]; then
        out="$arg"
    fi
    if [ "$prev" = "-C" ]; then
        root="$arg"
    fi
    prev="$arg"
done
python3 - "$out" "$root" <<'PY'
import pathlib
import sys
import zipfile

out = pathlib.Path(sys.argv[1])
root = pathlib.Path(sys.argv[2])
with zipfile.ZipFile(out, "w") as archive:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            archive.writestr(path.relative_to(root).as_posix(), path.read_bytes())
PY
""",
    )

    working_root = tmp_path / "work"
    indexes_root = working_root / "apt-indexes"
    indexes_root.mkdir(parents=True)
    packages = (
        b"Package: git\n"
        b"Version: 1:2.43.0-1ubuntu7\n"
        b"Filename: pool/main/g/git_2.43.0_arm64.deb\n"
        b"Depends: \n\n"
    )
    for repo_name in (
        "ubuntu-security-main",
        "ubuntu-updates-main",
        "ubuntu-main",
        "ubuntu-security-universe",
        "ubuntu-updates-universe",
        "ubuntu-universe",
    ):
        with gzip.open(indexes_root / f"{repo_name}.Packages.gz", "wb") as handle:
            handle.write(packages)
    apt_downloads = working_root / "downloads" / "apt"
    apt_downloads.mkdir(parents=True)
    (apt_downloads / "git_2.43.0_arm64.deb").write_bytes(b"fake deb")

    target_root = tmp_path / "target"
    env = isolated_tmp_env(tmp_path)
    env["PATH"] = fake_bin.as_posix() + os.pathsep + env.get("PATH", "")
    env["JAVA_HOME"] = fake_jdk.as_posix()
    env["FAKE_DEB_DATA_TAR"] = data_tar.as_posix()
    env["XDG_CACHE_HOME"] = (tmp_path / "cache").as_posix()

    completed = subprocess.run(
        [
            find_bash(),
            (workspace / "scripts" / "build-tavern-dependency-packs.sh").as_posix(),
            "--runtime-rid",
            "linux-arm64",
            "--target-root",
            target_root.as_posix(),
            "--working-root",
            working_root.as_posix(),
            "--include",
            "git",
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(workspace),
        env=env,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    manifest = json.loads((target_root / "git.manifest.json").read_text(encoding="utf-8"))
    archive_path = target_root / manifest["archiveFile"]
    with zipfile.ZipFile(archive_path) as archive:
        archive_files = sorted(name for name in archive.namelist() if not name.endswith("/"))
    assert sorted(manifest["files"]) == archive_files
    assert "git/.sillydroid-dedup-links.tsv" in archive_files
    assert "git/libexec/git-core/git-remote-http" not in archive_files


def test_publish_script_skips_release_when_metadata_fetch_fails(tmp_path: pathlib.Path) -> None:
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
                    {"name": "app.update.json", "browser_download_url": f"{base_url}/missing"},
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
                    {"name": "app.update.json", "browser_download_url": f"{base_url}/meta.json"},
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
        assert state["release"]["apk"]["sizeBytes"] == 123
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize(
    "option",
    ["--base-tag", "--source-repo", "--source-ref", "--upstream-base", "--output-dir", "--work-dir"],
)
def test_export_upstream_patches_rejects_missing_option_value(option: str) -> None:
    completed = subprocess.run(
        [find_bash(), EXPORT_PATCHES_SCRIPT.as_posix(), option],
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
    ["--source-repo", "--source-ref", "--upstream-base", "--output-dir", "--work-dir"],
)
def test_export_upstream_patches_does_not_swallow_following_option(option: str) -> None:
    completed = subprocess.run(
        [find_bash(), EXPORT_PATCHES_SCRIPT.as_posix(), option, "--help"],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


def test_export_upstream_patches_base_tag_does_not_swallow_following_option() -> None:
    completed = subprocess.run(
        [find_bash(), EXPORT_PATCHES_SCRIPT.as_posix(), "--base-tag", "--source-repo", "owner/repo"],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert "Missing value for --base-tag" in completed.stderr
