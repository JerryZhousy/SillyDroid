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
from typing import Dict, List

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent

COMMON_SCRIPT = SCRIPTS_DIR / "android-build-common.sh"
RESOLVE_SCRIPT = SCRIPTS_DIR / "resolve-tavern-build-plan.sh"
DEPENDENCY_PACKS_SCRIPT = SCRIPTS_DIR / "build-tavern-dependency-packs.sh"
SYNC_BOOTSTRAP_SCRIPT = SCRIPTS_DIR / "sync-tavern-android-bootstrap.sh"
READ_CONFIG_SCRIPT = SCRIPTS_DIR / "read-sillydroid-build-config.py"
EXTRACT_SCRIPT = SCRIPTS_DIR / "extract-with-progress.py"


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
    "option",
    ["--tavern-tag", "--build-type", "--patch-set", "--compare-base", "--compare-head"],
)
def test_build_plan_rejects_missing_option_value(tmp_path: pathlib.Path, option: str) -> None:
    completed = subprocess.run(
        [find_bash(), RESOLVE_SCRIPT.as_posix(), option],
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
    ["--tavern-tag", "--build-type", "--patch-set", "--compare-base", "--compare-head"],
)
def test_build_plan_does_not_swallow_following_option_as_value(
    tmp_path: pathlib.Path, option: str
) -> None:
    completed = subprocess.run(
        [find_bash(), RESOLVE_SCRIPT.as_posix(), option, "--no-patches"],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


def test_download_fallback_cleans_partial_destination_on_failure(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(tmp_path, "android-build-common.sh")
    fake_bin = tmp_path / "bin"
    write_executable(
        fake_bin / "curl",
        """#!/bin/sh
out=""
prev=""
for arg in "$@"; do
    if [ "$prev" = "--output" ]; then
        out="$arg"
    fi
    prev="$arg"
done
printf 'partial' > "$out"
exit 22
""",
    )

    env = isolated_tmp_env(tmp_path)
    env["PATH"] = fake_bin.as_posix() + os.pathsep + env.get("PATH", "")
    destination = workspace / "out" / "artifact.zip"
    completed = subprocess.run(
        [
            find_bash(),
            "-c",
            'set -euo pipefail; source "$1"; sillydroid_download_file_if_missing "https://example.invalid/artifact.zip" "$2"',
            "bash",
            (workspace / "scripts" / "android-build-common.sh").as_posix(),
            destination.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )

    assert completed.returncode != 0, completed.stdout
    assert not destination.exists()
    assert not pathlib.Path(f"{destination}.part").exists()


def test_dependency_packs_config_with_utf8_bom_is_respected(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(
        tmp_path,
        "build-tavern-dependency-packs.sh",
        "android-build-common.sh",
    )
    config = {"build": {"includeDependencyPacks": []}}
    (workspace / "sillydroid-build-config.json").write_text(
        json.dumps(config), encoding="utf-8-sig"
    )

    fake_jdk = tmp_path / "jdk"
    for name in ("java", "jar"):
        write_executable(fake_jdk / "bin" / name, "#!/bin/sh\nexit 0\n")

    target_root = tmp_path / "target"
    working_root = tmp_path / "work"
    env = isolated_tmp_env(tmp_path)
    env["JAVA_HOME"] = fake_jdk.as_posix()
    env["XDG_CACHE_HOME"] = (tmp_path / "cache").as_posix()

    completed = subprocess.run(
        [
            find_bash(),
            (workspace / "scripts" / "build-tavern-dependency-packs.sh").as_posix(),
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
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    index = json.loads((target_root / "component-index.json").read_text(encoding="utf-8"))
    assert index["dependencyPacks"] == []


def test_sync_bootstrap_does_not_leave_partial_patch_application(tmp_path: pathlib.Path) -> None:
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
                "setId": "wave7-set",
                "baseTag": "1.19.0",
                "path": "patches/tavern/1.19.0",
                "required": False,
            },
        }
    }
    (workspace / "sillydroid-build-config.json").write_text(
        json.dumps(config), encoding="utf-8"
    )

    patch_dir = workspace / "patches" / "tavern" / "1.19.0"
    patch_dir.mkdir(parents=True)
    good_patch = patch_dir / "0001-good.patch"
    bad_patch = patch_dir / "0002-bad.patch"
    good_patch.write_text("good patch\n", encoding="utf-8")
    bad_patch.write_text("bad patch\n", encoding="utf-8")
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
            ("SillyTavern-1.19.0/app.txt", b"original\n"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))

    fake_bin = tmp_path / "bin"
    write_executable(
        fake_bin / "git",
        """#!/bin/sh
payload=""
prev=""
check=0
last=""
for arg in "$@"; do
    if [ "$prev" = "-C" ]; then
        payload="$arg"
    fi
    if [ "$arg" = "--check" ]; then
        check=1
    fi
    prev="$arg"
    last="$arg"
done
case "$last" in
    *bad*) exit 1 ;;
esac
if [ "$check" = "0" ]; then
    case "$last" in
        *good*) printf 'patched\n' >> "$payload/app.txt" ;;
    esac
fi
exit 0
""",
    )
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
    payload_app = working_root / "source" / "SillyTavern-1.19.0" / "app.txt"
    assert payload_app.read_text(encoding="utf-8") == "original\n"
    manifest = json.loads(
        (target_root / "server-source-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["patches"]["applied"] is False
    assert "apply_check_failed(0002-bad.patch)" in manifest["patches"]["skippedReason"]
