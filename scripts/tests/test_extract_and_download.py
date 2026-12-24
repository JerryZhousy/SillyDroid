from __future__ import annotations

import importlib.util
import io
import pathlib
import stat
import subprocess
import sys
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent
EXTRACT_SCRIPT = SCRIPTS_DIR / "extract-with-progress.py"
DOWNLOAD_SCRIPT = SCRIPTS_DIR / "download-with-progress.py"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


extract_mod = load_module("extract_with_progress", EXTRACT_SCRIPT)
download_mod = load_module("download_with_progress", DOWNLOAD_SCRIPT)


def make_tar(path: pathlib.Path, entries: list[tuple[tarfile.TarInfo, bytes]]) -> pathlib.Path:
    with tarfile.open(path, "w") as archive:
        for info, data in entries:
            if info.isfile():
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                archive.addfile(info)
    return path


def make_zip(path: pathlib.Path, entries: list[tuple[zipfile.ZipInfo, bytes]]) -> pathlib.Path:
    with zipfile.ZipFile(path, "w") as archive:
        for info, data in entries:
            archive.writestr(info, data)
    return path


def file_entry(name: str, data: bytes) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    return info, data


def zip_file_entry(name: str, data: bytes) -> tuple[zipfile.ZipInfo, bytes]:
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    return info, data


def zip_symlink_entry(name: str, target: str) -> tuple[zipfile.ZipInfo, bytes]:
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info, target.encode("utf-8")


@pytest.mark.parametrize("bad_name", ["../evil.txt", "/tmp/evil.txt", "C:/evil.txt", "a/../../evil.txt", "a\\..\\evil.txt"])
def test_strip_path_rejects_unsafe_names(bad_name: str) -> None:
    with pytest.raises(ValueError):
        extract_mod.strip_path(bad_name, 0)


def test_strip_path_strips_components() -> None:
    assert extract_mod.strip_path("./root/sub/file.txt", 1) == "sub/file.txt"
    assert extract_mod.strip_path("root/file.txt", 2) is None


@pytest.mark.parametrize("bad_name", ["../evil.txt", "/tmp/evil.txt", "C:/evil.txt"])
def test_extract_tar_rejects_unsafe_member(tmp_path: pathlib.Path, bad_name: str) -> None:
    archive = make_tar(tmp_path / "bad.tar", [file_entry(bad_name, b"evil")])
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(ValueError):
        extract_mod.extract_tar(archive, destination, "test", 0, False)
    assert not (tmp_path / "evil.txt").exists()


def test_extract_tar_rejects_symlink_escape(tmp_path: pathlib.Path) -> None:
    link = tarfile.TarInfo("link")
    link.type = tarfile.SYMTYPE
    link.linkname = "../../outside"
    archive = make_tar(tmp_path / "symlink.tar", [(link, b""), file_entry("link/evil.txt", b"evil")])
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(ValueError):
        extract_mod.extract_tar(archive, destination, "test", 0, False)
    assert not (tmp_path / "outside").exists()


def test_extract_zip_rejects_unsafe_member(tmp_path: pathlib.Path) -> None:
    for bad_name in ("../evil.txt", "/tmp/evil.txt", "C:/evil.txt"):
        archive = make_zip(tmp_path / "bad.zip", [zip_file_entry(bad_name, b"evil")])
        destination = tmp_path / "out"
        destination.mkdir(exist_ok=True)
        with pytest.raises(ValueError):
            extract_mod.extract_zip(archive, destination, "test", 0, False)
        assert not (tmp_path / "evil.txt").exists()


def test_extract_zip_rejects_symlink_escape(tmp_path: pathlib.Path) -> None:
    archive = make_zip(
        tmp_path / "symlink.zip",
        [zip_symlink_entry("link", "../../outside"), zip_file_entry("link/evil.txt", b"evil")],
    )
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(ValueError):
        extract_mod.extract_zip(archive, destination, "test", 0, False)
    assert not (destination / "link").exists()
    assert not (tmp_path / "outside").exists()


def test_extract_normal_zip_via_cli(tmp_path: pathlib.Path) -> None:
    archive = make_zip(
        tmp_path / "normal.zip",
        [zip_file_entry("pkg/hello.txt", b"hello zip"), zip_file_entry("pkg/sub/data.bin", b"12345")],
    )
    destination = tmp_path / "out"
    result = subprocess.run(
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
            "1",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (destination / "hello.txt").read_bytes() == b"hello zip"
    assert (destination / "sub" / "data.bin").read_bytes() == b"12345"
    assert "解压中" in result.stderr


def test_extract_normal_tar_via_cli(tmp_path: pathlib.Path) -> None:
    archive = make_tar(
        tmp_path / "normal.tar",
        [file_entry("hello.txt", b"hello tar"), file_entry("sub/data.bin", b"12345")],
    )
    destination = tmp_path / "out"
    result = subprocess.run(
        [
            sys.executable,
            str(EXTRACT_SCRIPT),
            "--archive",
            str(archive),
            "--destination",
            str(destination),
            "--label",
            "test",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (destination / "hello.txt").read_bytes() == b"hello tar"
    assert (destination / "sub" / "data.bin").read_bytes() == b"12345"
    assert "解压中" in result.stderr


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    full_body = b"complete payload" * 1024
    partial_body = b"truncated payload"

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/full":
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.full_body)))
            self.end_headers()
            self.wfile.write(self.full_body)
        elif self.path == "/truncated":
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.partial_body) + 4096))
            self.end_headers()
            self.wfile.write(self.partial_body)
        else:
            self.send_response(404)
            self.end_headers()


@pytest.fixture()
def http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_download_complete_response(http_server: str, tmp_path: pathlib.Path) -> None:
    destination = tmp_path / "file.bin"
    task = download_mod.DownloadTask(1, "full", f"{http_server}/full", str(destination))
    download_mod.download_one(task)
    assert destination.read_bytes() == _Handler.full_body
    assert not pathlib.Path(f"{destination}.part").exists()
    snapshot = task.snapshot()
    assert snapshot["status"] == "completed"
    assert snapshot["downloaded"] == len(_Handler.full_body)


def test_download_truncated_response_fails_and_cleans_temp(http_server: str, tmp_path: pathlib.Path) -> None:
    destination = tmp_path / "file.bin"
    destination.write_bytes(b"existing")
    task = download_mod.DownloadTask(1, "truncated", f"{http_server}/truncated", str(destination))
    with pytest.raises(Exception):
        download_mod.download_one(task)
    assert destination.read_bytes() == b"existing"
    assert not pathlib.Path(f"{destination}.part").exists()
    snapshot = task.snapshot()
    assert snapshot["status"] == "failed"
    assert snapshot["error"]


def test_download_content_length_mismatch_and_timeout(monkeypatch, tmp_path: pathlib.Path) -> None:
    captured: dict[str, object] = {}

    class FakeResponse:
        headers = {"Content-Length": "100"}

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def read(self, size: int = -1) -> bytes:
            if captured.get("sent"):
                return b""
            captured["sent"] = True
            return b"only a few bytes"

    def fake_urlopen(request, timeout=None):
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(download_mod.urllib.request, "urlopen", fake_urlopen)

    destination = tmp_path / "file.bin"
    task = download_mod.DownloadTask(1, "fake", "http://example.invalid/file.bin", str(destination))
    with pytest.raises(IOError):
        download_mod.download_one(task)
    assert captured["timeout"] == download_mod.DOWNLOAD_TIMEOUT
    assert download_mod.DOWNLOAD_TIMEOUT == 30.0
    assert not destination.exists()
    assert not pathlib.Path(f"{destination}.part").exists()
    snapshot = task.snapshot()
    assert snapshot["status"] == "failed"
    assert snapshot["error"]
