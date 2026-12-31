from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent
GENERATE_SCRIPT = SCRIPTS_DIR / "generate-large-chat-fixture.py"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


generate_mod = load_module("generate_large_chat_fixture_wave5", GENERATE_SCRIPT)


@pytest.mark.parametrize(
    ("builder", "target_length"),
    [
        (generate_mod.build_html_message_body, 0),
        (generate_mod.build_html_message_body, 1),
        (generate_mod.build_html_message_body, 50),
        (generate_mod.build_fenced_html_message_body, 0),
        (generate_mod.build_fenced_html_message_body, 100),
        (generate_mod.build_fenced_html_message_body, 1000),
    ],
)
def test_html_message_body_respects_small_target_length(builder, target_length: int) -> None:
    body = builder(0, "StressTestBot", target_length)

    assert len(body) == target_length


def test_generate_fixture_cli_honors_small_html_message_length(tmp_path: pathlib.Path) -> None:
    output = tmp_path / "fixture.jsonl"
    completed = subprocess.run(
        [
            sys.executable,
            str(GENERATE_SCRIPT),
            "--output",
            str(output),
            "--mode",
            "html",
            "--message-count",
            "2",
            "--message-length",
            "50",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    lines = output.read_text(encoding="utf-8").splitlines()
    messages = [json.loads(line) for line in lines[1:]]
    assert len(messages) == 2
    assert all(len(message["mes"]) == 50 for message in messages)
