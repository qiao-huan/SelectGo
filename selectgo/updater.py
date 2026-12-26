"""自动更新：检查 GitHub Releases 最新版本、下载安装包并静默安装重启。

只依赖 requests；公开仓库无需 Token。仅在打包后的 Windows 可执行文件中执行安装，
源码运行时只做检查/下载，不会覆盖 Python 环境。
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from . import __version__

GITHUB_REPO = "qiao-huan/SelectGo"
RELEASES_LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
USER_AGENT = f"SelectGo/{__version__}"


class UpdateError(Exception):
    """可以直接展示给用户的更新错误。"""


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    download_url: str
    size: int = 0
    digest: str = ""


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    name: str
    notes: str
    html_url: str
    asset: ReleaseAsset | None = None


def parse_version(text: str) -> tuple[int, ...]:
    """把 'v2.1.0' / '2.1.0-beta' 解析成可比较的整数元组（忽略前缀与非数字后缀）。"""
    match = re.search(r"(\d+(?:\.\d+)*)", str(text or ""))
    if not match:
        return (0,)
    return tuple(int(part) for part in match.group(1).split("."))


def _normalized(parts: tuple[int, ...]) -> tuple[int, ...]:
    trimmed = list(parts)
    while len(trimmed) > 1 and trimmed[-1] == 0:
        trimmed.pop()
    return tuple(trimmed)


def is_newer(latest: str, current: str) -> bool:
    """latest 是否比 current 新（2.1.0 > 2.0.9；2.1 == 2.1.0）。"""
    a = _normalized(parse_version(latest))
    b = _normalized(parse_version(current))
    size = max(len(a), len(b))
    a = a + (0,) * (size - len(a))
    b = b + (0,) * (size - len(b))
    return a > b


def installer_asset_from(assets: list[ReleaseAsset], version: str = "") -> ReleaseAsset | None:
    """从 Release 资产里挑出安装包（SelectGo-Setup-*.exe），找不到返回 None。"""
    preferred = {f"selectgo-setup-{version.lstrip('v')}.exe".lower()} if version else set()
    installers = [
        asset
        for asset in assets
        if asset.name.lower().endswith(".exe")
        and ("setup" in asset.name.lower() or "installer" in asset.name.lower())
    ]
    if not installers:
        return None
    for asset in installers:
        if asset.name.lower() in preferred:
            return asset
    return installers[0]


def release_from_payload(data: dict) -> UpdateInfo:
    """解析 GitHub /releases/latest 返回的 JSON。"""
    if not isinstance(data, dict):
        raise UpdateError("更新服务返回了无法解析的数据")
    tag = str(data.get("tag_name") or "").strip()
    version = tag.lstrip("vV").strip()
    if not version:
        raise UpdateError("最新 Release 缺少版本标签")
    assets: list[ReleaseAsset] = []
    for item in data.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        if not name or not url:
            continue
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        assets.append(
            ReleaseAsset(
                name=name,
                download_url=url,
                size=max(0, size),
                digest=str(item.get("digest") or ""),
            )
        )
    return UpdateInfo(
        version=version,
        tag=tag,
        name=str(data.get("name") or tag),
        notes=str(data.get("body") or ""),
        html_url=str(data.get("html_url") or RELEASES_PAGE),
        asset=installer_asset_from(assets, version),
    )


def fetch_latest_release(
    timeout: float = 10.0,
    *,
    api_url: str | None = None,
    session: requests.Session | None = None,
) -> UpdateInfo:
    """请求 GitHub 最新 Release；网络/解析失败抛出 UpdateError。"""
    url = api_url or RELEASES_LATEST_API
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    getter = session.get if session is not None else requests.get
    try:
        resp = getter(url, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout as exc:
        raise UpdateError("检查更新超时，请稍后重试。") from exc
    except requests.exceptions.RequestException as exc:
        raise UpdateError(f"无法连接更新服务：{exc}") from exc
    status = int(getattr(resp, "status_code", 0) or 0)
    if status == 404:
        raise UpdateError("还没有发布任何版本。")
    if status >= 400:
        # GitHub API 未登录限流（共享出口 IP 常见 403/429）或服务端异常时，
        # 回退到 Releases 页面跳转 + 固定下载地址，不依赖 API 配额。
        if status in (403, 429) or status >= 500:
            try:
                return _fetch_latest_release_fallback(timeout=timeout, session=session)
            except UpdateError:
                pass
        raise UpdateError(f"更新服务返回错误（HTTP {status}）。")
    try:
        data = resp.json()
    except ValueError as exc:
        raise UpdateError("更新服务返回了无法解析的数据。") from exc
    return release_from_payload(data)


def _fetch_latest_release_fallback(
    *, timeout: float = 10.0, session: requests.Session | None = None
) -> UpdateInfo:
    """不经过 GitHub API：从 /releases/latest 的 302 跳转解析版本号，再探测安装包地址。"""
    headers = {"User-Agent": USER_AGENT}
    getter = session.get if session is not None else requests.get
    try:
        resp = getter(RELEASES_PAGE, headers=headers, timeout=timeout, allow_redirects=False)
    except requests.exceptions.RequestException as exc:
        raise UpdateError(f"无法连接更新服务：{exc}") from exc
    location = ""
    headers_obj = getattr(resp, "headers", None)
    if headers_obj is not None:
        location = str(headers_obj.get("Location") or headers_obj.get("location") or "")
    if not location:
        location = str(getattr(resp, "url", "") or "")
    match = re.search(r"/releases/tag/([^/?#]+)", location)
    if not match:
        raise UpdateError("无法获取最新版本信息。")
    tag = urllib.parse.unquote(match.group(1)).strip()
    version = tag.lstrip("vV").strip()
    if not version:
        raise UpdateError("最新 Release 缺少版本标签")
    html_url = f"https://github.com/{GITHUB_REPO}/releases/tag/{urllib.parse.quote(tag)}"
    setup_name = f"SelectGo-Setup-{version}.exe"
    download_url = (
        f"https://github.com/{GITHUB_REPO}/releases/download/"
        f"{urllib.parse.quote(tag)}/{urllib.parse.quote(setup_name)}"
    )
    asset: ReleaseAsset | None = None
    try:
        head = getattr(session, "head", None) if session is not None else None
        if head is None:
            head = requests.head
        hresp = head(download_url, headers=headers, timeout=timeout, allow_redirects=True)
        if int(getattr(hresp, "status_code", 999) or 999) < 400:
            try:
                size = int((getattr(hresp, "headers", {}) or {}).get("Content-Length") or 0)
            except (TypeError, ValueError):
                size = 0
            asset = ReleaseAsset(setup_name, download_url, max(0, size), "")
    except Exception:
        asset = None
    return UpdateInfo(
        version=version,
        tag=tag,
        name=f"选即 SelectGo {tag}",
        notes="",
        html_url=html_url,
        asset=asset,
    )


def check_for_update(
    current: str = __version__,
    timeout: float = 10.0,
    *,
    api_url: str | None = None,
    session: requests.Session | None = None,
) -> UpdateInfo | None:
    """有新版本时返回 UpdateInfo，否则返回 None。"""
    info = fetch_latest_release(timeout=timeout, api_url=api_url, session=session)
    return info if is_newer(info.version, current) else None


def default_update_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "SelectGo" / "updates"
    return Path(tempfile.gettempdir()) / "SelectGo-updates"


def _digest_matches(digest: str, sha256_hex: str) -> bool:
    text = (digest or "").strip().lower()
    if not text:
        return True
    if text.startswith("sha256:"):
        expected = text.split(":", 1)[1]
    else:
        expected = text
    return bool(expected) and expected == sha256_hex.lower()


def download_update(
    info: UpdateInfo,
    dest_dir: Path | str | None = None,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: tuple[float, float] = (15.0, 300.0),
    session: requests.Session | None = None,
) -> Path:
    """下载安装包到本地（临时 .part 文件完成后原子替换，校验大小与 SHA256）。"""
    asset = info.asset
    if asset is None:
        raise UpdateError("该版本没有可用的安装包（SelectGo-Setup-*.exe）。")
    target_dir = Path(dest_dir) if dest_dir is not None else default_update_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / Path(asset.name).name
    tmp = dest.with_name(dest.name + ".part")
    getter = session.get if session is not None else requests.get
    written = 0
    hasher = hashlib.sha256()
    try:
        with getter(
            asset.download_url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"},
            stream=True,
            timeout=timeout,
        ) as resp:
            status = int(getattr(resp, "status_code", 0) or 0)
            if status >= 400:
                raise UpdateError(f"下载安装包失败（HTTP {status}）。")
            total = asset.size
            if not total:
                try:
                    total = int(resp.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    total = 0
            with open(tmp, "wb") as handle:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateError("已取消下载。")
                    if not chunk:
                        continue
                    handle.write(chunk)
                    hasher.update(chunk)
                    written += len(chunk)
                    if progress is not None:
                        progress(written, total)
        actual_size = tmp.stat().st_size
        if asset.size and actual_size != asset.size:
            raise UpdateError(f"安装包大小校验失败（期望 {asset.size} 字节，实际 {actual_size} 字节）。")
        if not _digest_matches(asset.digest, hasher.hexdigest()):
            raise UpdateError("安装包 SHA256 校验失败，下载可能已损坏，请重试。")
        os.replace(tmp, dest)
        return dest
    except UpdateError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except requests.exceptions.RequestException as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise UpdateError(f"下载安装包失败：{exc}") from exc
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise UpdateError(f"写入安装包失败：{exc}") from exc


def is_self_update_supported() -> bool:
    """只有打包后的 Windows 可执行文件才能静默安装并重启。"""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def build_update_script(installer: Path, install_dir: Path, restart_exe: Path) -> str:
    """生成先静默安装、完成后自动重启新版本的临时 cmd 脚本内容。"""
    return (
        "@echo off\r\n"
        "ping 127.0.0.1 -n 2 >nul\r\n"
        f'"{installer}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS '
        f'/FORCECLOSEAPPLICATIONS /DIR="{install_dir}"\r\n'
        f'start "" "{restart_exe}" --silent\r\n'
    )


def launch_installer(installer: Path, *, current_exe: Path | str | None = None) -> Path:
    """启动静默安装，并在安装完成后自动重启 SelectGo；返回临时脚本路径。"""
    installer = Path(installer)
    exe = Path(current_exe) if current_exe is not None else Path(sys.executable)
    install_dir = exe.parent
    script = installer.with_name("selectgo_apply_update.cmd")
    script.write_text(build_update_script(installer, install_dir, exe), encoding="mbcs")
    subprocess.Popen(
        ["cmd", "/c", str(script)],
        cwd=str(installer.parent),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return script
