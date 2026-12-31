from __future__ import annotations

import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
from typing import Dict, Iterable

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = SCRIPTS_DIR.parent
RESOLVE_SCRIPT = SCRIPTS_DIR / "resolve-tavern-build-plan.sh"
READ_CONFIG_SCRIPT = SCRIPTS_DIR / "read-sillydroid-build-config.py"
BUILD_LOCAL_SCRIPT = SCRIPTS_DIR / "build-tavern-android-local.sh"

FAKE_GIT = """#!/bin/sh
case "$*" in
  *"config --get remote.origin.url"*) exit 1 ;;
  *"rev-parse"*) echo "1111111111111111111111111111111111111111"; exit 0 ;;
  *"tag --points-at"*) exit 0 ;;
  *"tag --list"*) exit 0 ;;
  *"diff --name-only"*) exit 0 ;;
esac
exit 0
"""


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
    raise RuntimeError("bash is required to run build plan tests")


def make_workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    workspace = tmp_path / "workspace"
    (workspace / "scripts").mkdir(parents=True)
    (workspace / "android-tavern").mkdir(parents=True)

    shutil.copy2(RESOLVE_SCRIPT, workspace / "scripts" / RESOLVE_SCRIPT.name)
    shutil.copy2(READ_CONFIG_SCRIPT, workspace / "scripts" / READ_CONFIG_SCRIPT.name)

    config = {
        "build": {
            "tavernVersion": "1.19.0",
            "buildType": "debug",
            "tavernSourcePatches": {
                "enabled": True,
                "setId": "configured-set",
                "baseTag": "1.19.0",
                "path": "patches/tavern/1.19.0",
                "required": True,
            },
        }
    }
    (workspace / "sillydroid-build-config.json").write_text(
        json.dumps(config), encoding="utf-8"
    )
    (workspace / "android-tavern" / "gradle.properties").write_text(
        "staiAndroidHostVersion=1.0.1\n", encoding="utf-8"
    )

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    git_path = fake_bin / "git"
    git_path.write_text(FAKE_GIT, encoding="utf-8")
    git_path.chmod(git_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return workspace


def offline_env(tmp_path: pathlib.Path) -> Dict[str, str]:
    env = os.environ.copy()
    fake_bin = tmp_path / "bin"
    env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
    # Force any accidental network request to fail fast instead of hanging.
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[key] = "http://127.0.0.1:1"
    for key in ("NO_PROXY", "no_proxy"):
        env[key] = ""
    return env


def run_plan(tmp_path: pathlib.Path, extra_args: Iterable[str]) -> Dict[str, str]:
    workspace = tmp_path / "workspace"
    if not workspace.exists():
        make_workspace(tmp_path)

    completed = subprocess.run(
        [
            find_bash(),
            (workspace / "scripts" / RESOLVE_SCRIPT.name).as_posix(),
            "--tavern-tag",
            "1.19.0",
            "--build-type",
            "debug",
            *extra_args,
        ],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(tmp_path),
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    plan: Dict[str, str] = {}
    for line in completed.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            plan[key] = value
    return plan


def test_plan_default_patch_state(tmp_path: pathlib.Path) -> None:
    plan = run_plan(tmp_path, [])
    assert plan["patch_set_enabled"] == "true"
    assert plan["patch_applies"] == "true"
    assert plan["patch_set_id"] == "configured-set"


def test_plan_no_patches_disables_patch_apply(tmp_path: pathlib.Path) -> None:
    plan = run_plan(tmp_path, ["--no-patches"])
    assert plan["patch_set_enabled"] == "false"
    assert plan["patch_applies"] == "false"
    assert plan["patch_set_id"] == "configured-set"


def test_plan_patch_set_overrides_set_id(tmp_path: pathlib.Path) -> None:
    plan = run_plan(tmp_path, ["--patch-set", "custom-set"])
    assert plan["patch_set_enabled"] == "true"
    assert plan["patch_applies"] == "true"
    assert plan["patch_set_id"] == "custom-set"


def test_local_script_rejects_missing_option_value(tmp_path: pathlib.Path) -> None:
    completed = subprocess.run(
        [find_bash(), BUILD_LOCAL_SCRIPT.as_posix(), "--tavern-tag"],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(WORKSPACE_ROOT),
        timeout=60,
    )
    assert completed.returncode != 0
    assert "缺少取值" in completed.stderr
