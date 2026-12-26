from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest
import requests

from selectgo import updater


class FakeResponse:
    def __init__(self, status=200, payload=None, chunks=None, headers=None):
        self.status_code = status
        self._payload = payload
        self._chunks = list(chunks or [])
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    def iter_content(self, chunk_size=1):
        for chunk in self._chunks:
            yield chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, response, head_response=None):
        self.response = response
        self.head_response = head_response
        self.calls = []
        self.head_calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def head(self, url, **kwargs):
        self.head_calls.append((url, kwargs))
        return self.head_response or FakeResponse(404, {})


def test_version_parsing_and_comparison() -> None:
    assert updater.parse_version("v2.1.0") == (2, 1, 0)
    assert updater.parse_version("2.1.0-beta.1") == (2, 1, 0)
    assert updater.parse_version("") == (0,)
    assert updater.is_newer("2.1.0", "2.0.0")
    assert updater.is_newer("2.0.10", "2.0.9")
    assert updater.is_newer("2.1", "2.1.0") is False
    assert updater.is_newer("2.0.0", "2.0.0") is False
    assert updater.is_newer("1.9.9", "2.0.0") is False


def test_release_payload_picks_installer_asset() -> None:
    payload = {
        "tag_name": "v2.1.0",
        "name": "选即 SelectGo v2.1.0",
        "body": "notes",
        "html_url": "https://github.com/qiao-huan/SelectGo/releases/tag/v2.1.0",
        "assets": [
            {
                "name": "SelectGo-v2.1.0-win64-portable.zip",
                "browser_download_url": "https://example.com/portable.zip",
                "size": 100,
            },
            {
                "name": "SelectGo-Setup-2.1.0.exe",
                "browser_download_url": "https://example.com/setup.exe",
                "size": 200,
                "digest": "sha256:abcd",
            },
        ],
    }
    info = updater.release_from_payload(payload)
    assert info.version == "2.1.0"
    assert info.tag == "v2.1.0"
    assert info.asset is not None
    assert info.asset.name == "SelectGo-Setup-2.1.0.exe"
    assert info.asset.size == 200
    assert info.asset.digest == "sha256:abcd"

    # 只有便携包时没有可用安装包
    payload["assets"] = payload["assets"][:1]
    info2 = updater.release_from_payload(payload)
    assert info2.asset is None
    with pytest.raises(updater.UpdateError):
        updater.release_from_payload({"tag_name": ""})


def test_check_for_update_and_error_mapping() -> None:
    payload = {"tag_name": "v9.9.9", "name": "new", "body": "", "assets": []}
    sess = FakeSession(FakeResponse(200, payload))
    info = updater.check_for_update("2.1.0", session=sess)
    assert info is not None and info.version == "9.9.9"
    # 已是最新版本返回 None
    sess_same = FakeSession(FakeResponse(200, {"tag_name": "v2.1.0", "assets": []}))
    assert updater.check_for_update("2.1.0", session=sess_same) is None

    with pytest.raises(updater.UpdateError) as err:
        updater.check_for_update("2.1.0", session=FakeSession(FakeResponse(404, {})))
    assert "还没有发布" in str(err.value)
    with pytest.raises(updater.UpdateError):
        updater.check_for_update("2.1.0", session=FakeSession(requests.exceptions.Timeout("boom")))
    with pytest.raises(updater.UpdateError):
        updater.check_for_update("2.1.0", session=FakeSession(FakeResponse(200, ValueError("bad"))))
    # 403/500 且回退也拿不到有效跳转 -> 仍报错
    with pytest.raises(updater.UpdateError):
        updater.check_for_update("2.1.0", session=FakeSession(FakeResponse(500, {})))


def test_api_rate_limit_falls_back_to_releases_redirect() -> None:
    class FallbackSession(FakeSession):
        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            if "api.github.com" in url:
                return FakeResponse(403, {})
            return FakeResponse(
                302,
                {},
                headers={"Location": "https://github.com/qiao-huan/SelectGo/releases/tag/v2.1.1"},
            )

    sess = FallbackSession(
        None,
        head_response=FakeResponse(200, {}, headers={"Content-Length": "32236420"}),
    )
    info = updater.check_for_update("2.1.0", session=sess)
    assert info is not None
    assert info.version == "2.1.1"
    assert info.tag == "v2.1.1"
    assert info.asset is not None
    assert info.asset.name == "SelectGo-Setup-2.1.1.exe"
    assert info.asset.size == 32236420
    assert info.asset.download_url.endswith("/releases/download/v2.1.1/SelectGo-Setup-2.1.1.exe")
    assert any("releases/latest" in url for url, _ in sess.calls)
    assert sess.calls[-1][1]["allow_redirects"] is False


def test_download_update_verifies_size_digest_and_progress(tmp_path) -> None:
    data = b"MZ" + b"x" * 5000
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    asset = updater.ReleaseAsset(
        name="SelectGo-Setup-2.1.0.exe",
        download_url="https://example.com/setup.exe",
        size=len(data),
        digest=digest,
    )
    info = updater.UpdateInfo("2.1.0", "v2.1.0", "n", "", "https://example.com", asset)
    chunks = [data[:1000], b"", data[1000:3000], data[3000:]]
    sess = FakeSession(FakeResponse(200, chunks=chunks, headers={"Content-Length": str(len(data))}))
    events: list[tuple[int, int]] = []
    out = updater.download_update(info, tmp_path / "updates", progress=lambda w, t: events.append((w, t)), session=sess)
    assert out == tmp_path / "updates" / "SelectGo-Setup-2.1.0.exe"
    assert out.read_bytes() == data
    assert events and events[-1] == (len(data), len(data))
    assert not out.with_name(out.name + ".part").exists()
    assert sess.calls[0][1]["stream"] is True

    # SHA256 不匹配：报错且不留下目标文件/临时文件
    bad_asset = updater.ReleaseAsset(asset.name, asset.download_url, len(data), "sha256:" + "0" * 64)
    bad_info = updater.UpdateInfo("2.1.0", "v2.1.0", "n", "", "https://example.com", bad_asset)
    bad_dir = tmp_path / "bad"
    with pytest.raises(updater.UpdateError) as err:
        updater.download_update(bad_info, bad_dir, session=FakeSession(FakeResponse(200, chunks=[data])))
    assert "SHA256" in str(err.value)
    assert not (bad_dir / asset.name).exists()
    assert not list(bad_dir.glob("*.part"))

    # 大小不匹配
    wrong_size = updater.ReleaseAsset(asset.name, asset.download_url, len(data) + 5, "")
    with pytest.raises(updater.UpdateError) as err2:
        updater.download_update(
            updater.UpdateInfo("2.1.0", "v2.1.0", "n", "", "https://example.com", wrong_size),
            tmp_path / "wrong",
            session=FakeSession(FakeResponse(200, chunks=[data])),
        )
    assert "大小校验失败" in str(err2.value)

    # 取消下载
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(updater.UpdateError) as err3:
        updater.download_update(
            info,
            tmp_path / "cancel",
            cancel_event=cancel,
            session=FakeSession(FakeResponse(200, chunks=[data])),
        )
    assert "已取消" in str(err3.value)

    # 没有安装包资产
    no_asset = updater.UpdateInfo("2.1.0", "v2.1.0", "n", "", "https://example.com", None)
    with pytest.raises(updater.UpdateError):
        updater.download_update(no_asset, tmp_path / "none", session=sess)


def test_build_update_script_contains_silent_flags_and_restart(tmp_path) -> None:
    installer = tmp_path / "SelectGo-Setup-2.1.0.exe"
    exe = tmp_path / "App Folder" / "SelectGo.exe"
    script = updater.build_update_script(installer, exe.parent, exe)
    assert "@echo off" in script
    assert "/VERYSILENT" in script and "/SUPPRESSMSGBOXES" in script
    assert "/CLOSEAPPLICATIONS" in script and "/FORCECLOSEAPPLICATIONS" in script
    assert f'/DIR="{exe.parent}"' in script
    assert f'start "" "{exe}" --silent' in script
