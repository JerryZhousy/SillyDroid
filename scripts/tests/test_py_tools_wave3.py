from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import zipfile

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent
READ_CONFIG_SCRIPT = SCRIPTS_DIR / "read-sillydroid-build-config.py"
VALIDATE_SCRIPT = SCRIPTS_DIR / "validate-android-system-git.py"
GENERATE_SCRIPT = SCRIPTS_DIR / "generate-large-chat-fixture.py"
EXTRACT_SCRIPT = SCRIPTS_DIR / "extract-with-progress.py"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


validate_mod = load_module("validate_android_system_git", VALIDATE_SCRIPT)


def test_validate_resolves_native_lib_dir_for_split_apk_pm_path(monkeypatch) -> None:
    package = "com.jm.sillydroid"
    install_root = "/data/app/~~abc/com.jm.sillydroid-xyz"
    calls: list[tuple[str, ...]] = []

    def fake_run_adb(serial, *args, input_text=None, check=True):
        calls.append(args)
        if args == ("shell", "pm", "path", package):
            return subprocess.CompletedProcess(
                args,
                0,
                f"package:{install_root}/base.apk\n"
                f"package:{install_root}/split_config.arm64_v8a.apk\n",
                "",
            )
        if args == ("shell", "ls", "-1", f"{install_root}/lib"):
            return subprocess.CompletedProcess(args, 0, "arm64\n", "")
        if args == ("shell", "getprop", "ro.product.cpu.abi"):
            return subprocess.CompletedProcess(args, 0, "arm64-v8a\n", "")
        return subprocess.CompletedProcess(args, 1, "", f"unexpected adb args: {args}")

    monkeypatch.setattr(validate_mod, "run_adb", fake_run_adb)

    assert validate_mod.resolve_native_lib_dir(None, package) == f"{install_root}/lib/arm64"
    assert ("shell", "ls", "-1", f"{install_root}/lib") in calls


def test_extract_rejects_negative_strip_components(tmp_path: pathlib.Path) -> None:
    archive = tmp_path / "sample.zip"
    with zipfile.ZipFile(archive, "w") as zip_archive:
        zip_archive.writestr("pkg/hello.txt", "hello")

    destination = tmp_path / "out"
    completed = subprocess.run(
        [
            sys.executable,
            str(EXTRACT_SCRIPT),
            "--archive",
            str(archive),
            "--destination",
            str(destination),
            "--label",
            "test",
            "--strip-components",
            "-1",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert completed.returncode != 0
    assert "strip-components" in completed.stderr
    assert not (destination / "hello.txt").exists()
    assert not (destination / "pkg" / "hello.txt").exists()


@pytest.mark.parametrize(
    ("extra_args", "option"),
    [
        (["--message-count", "1", "--message-length", "-5"], "--message-length"),
        (["--message-count", "-1", "--message-length", "100"], "--message-count"),
    ],
)
def test_generate_fixture_rejects_negative_counts(
    tmp_path: pathlib.Path, extra_args: list[str], option: str
) -> None:
    output = tmp_path / "fixture.jsonl"
    completed = subprocess.run(
        [
            sys.executable,
            str(GENERATE_SCRIPT),
            "--output",
            str(output),
            *extra_args,
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert completed.returncode != 0
    assert option in completed.stderr
    assert not output.exists()


def test_read_config_accepts_utf8_bom(tmp_path: pathlib.Path) -> None:
    config_path = tmp_path / "sillydroid-build-config.json"
    config_path.write_text(
        json.dumps({"build": {"tavernVersion": "1.19.0"}}),
        encoding="utf-8-sig",
    )

    completed = subprocess.run(
        [
            sys.executable,
            str(READ_CONFIG_SCRIPT),
            str(config_path),
            "build.tavernVersion",
            "fallback",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "1.19.0"
