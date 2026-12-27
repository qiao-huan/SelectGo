"""把各版本便携包发布为 GitHub Releases（需要带 repo 权限的 GitHub Token）。

用法：
    set GITHUB_TOKEN=ghp_xxx
    python scripts/publish_releases.py
    python scripts/publish_releases.py --dry-run

Token 也可用 `--token` 传入。脚本会读取 docs/releases/vX.Y.Z.md 作为 Release 说明，
上传对应便携包 zip；若 Release 已存在则补充缺失的 asset 并更新说明。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = [
    "v1.0.0",
    "v1.1.0",
    "v1.2.0",
    "v1.3.0",
    "v1.4.0",
    "v1.5.0",
    "v1.6.0",
    "v1.7.0",
    "v1.8.0",
    "v2.0.0",
    "v2.1.0",
    "v2.1.1",
    "v2.1.2",
]
DEFAULT_REPO = "qiao-huan/SelectGo"


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.lstrip("v").split("."))


def assets_for(version: str) -> list[Path]:
    """返回某个版本需要上传的本地资产（便携包 + 从 v2.1.0 起的安装包）。"""
    found: list[Path] = []
    portable_name = (
        f"SelectGo-{version}-win64-portable.zip"
        if _version_tuple(version) >= (2, 0, 0)
        else f"HuaYi-{version}-win64-portable.zip"
    )
    portable_candidates = [
        ROOT / "dist" / portable_name,
        ROOT / "build" / "release-assets" / portable_name,
    ]
    for path in portable_candidates:
        if path.is_file():
            found.append(path)
            break
    if _version_tuple(version) >= (2, 1, 0):
        setup_name = f"SelectGo-Setup-{version.lstrip('v')}.exe"
        for path in (
            ROOT / "dist" / setup_name,
            ROOT / "build" / "release-assets" / setup_name,
        ):
            if path.is_file():
                found.append(path)
                break
    return found


def release_name(version: str) -> str:
    if _version_tuple(version) >= (2, 0, 0):
        return f"选即 SelectGo {version}"
    return f"划译 HuaYi {version}"


def release_body(version: str) -> str:
    notes = ROOT / "docs" / "releases" / f"{version}.md"
    body = notes.read_text(encoding="utf-8").strip() if notes.is_file() else f"Release {version}"
    assets = assets_for(version)
    if assets:
        lines = [f"- `{asset.name}`（{asset.stat().st_size / 1024 / 1024:.1f} MB）" for asset in assets]
        body += "\n\n**下载**：\n" + "\n".join(lines)
    return body


def api_request(method: str, url: str, token: str, data: bytes | None = None, *, content_type: str = "application/json"):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "SelectGo-Release-Publisher",
    }
    if data is not None:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw.decode("utf-8")) if raw else None)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        return exc.code, detail


def ensure_release(repo: str, token: str, version: str) -> dict:
    status, data = api_request("GET", f"https://api.github.com/repos/{repo}/releases/tags/{version}", token)
    if status == 200 and isinstance(data, dict):
        return data
    payload = json.dumps(
        {
            "tag_name": version,
            "target_commitish": "main",
            "name": release_name(version),
            "body": release_body(version),
            "draft": False,
            "prerelease": False,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    status, data = api_request("POST", f"https://api.github.com/repos/{repo}/releases", token, payload)
    if status not in (200, 201) or not isinstance(data, dict):
        raise RuntimeError(f"创建 Release {version} 失败（HTTP {status}）：{data}")
    return data


def upload_asset(upload_url: str, token: str, asset: Path, existing: set[str]) -> None:
    if asset.name in existing:
        print(f"  asset 已存在，跳过：{asset.name}")
        return
    url = upload_url.split("{", 1)[0] + f"?name={urllib.parse.quote(asset.name)}"
    data = asset.read_bytes()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "SelectGo-Release-Publisher",
        "Content-Type": "application/zip",
    }
    last_error = ""
    for attempt in range(1, 7):
        try:
            import requests

            resp = requests.post(url, headers=headers, data=data, timeout=(30, 420))
            if resp.status_code in (200, 201):
                print(f"  asset 上传成功：{asset.name}（{asset.stat().st_size / 1024 / 1024:.1f} MB）")
                return
            if resp.status_code == 422 and "already_exists" in resp.text:
                print(f"  asset 已存在，跳过：{asset.name}")
                return
            last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
        except Exception as exc:  # 网络抖动（连接被重置等）时重试
            last_error = repr(exc)
        print(f"  上传 {asset.name} 失败（第 {attempt} 次）：{last_error}")
        if attempt < 6:
            time.sleep(min(30, 4 * attempt))
    raise RuntimeError(f"上传 {asset.name} 失败：{last_error}")


def load_token() -> str:
    """按优先级读取 Token：参数 > 环境变量 > ~/.selectgo/github_token（本地私有文件）。"""
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        return token
    token_file = Path.home() / ".selectgo" / "github_token"
    try:
        if token_file.is_file():
            return token_file.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="发布 SelectGo GitHub Releases")
    parser.add_argument("--repo", default=os.environ.get("SELECTGO_REPO", DEFAULT_REPO))
    parser.add_argument("--token", default="")
    parser.add_argument("--dry-run", action="store_true", help="只检查版本说明与资产文件，不访问网络")
    parser.add_argument("--push", action="store_true", help="先执行 git push 当前分支与 tag 到 origin")
    args = parser.parse_args()

    plans = []
    for version in VERSIONS:
        plans.append((version, assets_for(version)))
    if args.dry_run:
        for version, assets in plans:
            print(f"{version}: " + (", ".join(a.name for a in assets) if assets else "本地无资产（检查远端）"))
        print("dry-run 完成，缺少本地资产的版本：", [v for v, a in plans if not a] or "无")
        return 0
    token = (args.token or "").strip() or load_token()
    if not token:
        print("缺少 GitHub Token：请设置环境变量 GITHUB_TOKEN、使用 --token，或写入 ~/.selectgo/github_token。", file=sys.stderr)
        return 2
    if args.push:
        import subprocess

        subprocess.run(["git", "push", "-u", "origin", "HEAD", "--tags"], cwd=str(ROOT), check=True)

    for version, local_assets in plans:
        names = ", ".join(a.name for a in local_assets) if local_assets else "（本地无历史包，检查远端）"
        print(f"发布 {version}：{names}")
        release = ensure_release(args.repo, token, version)
        remote_assets = release.get("assets", [])
        existing = {item.get("name", "") for item in remote_assets}
        if not local_assets:
            if any(item.get("state") == "uploaded" for item in remote_assets):
                print("  远端已有资产，跳过")
                continue
            print(f"  {version} 缺少本地资产且远端无资产", file=sys.stderr)
            return 2
        for asset in local_assets:
            upload_asset(release["upload_url"], token, asset, existing)
    print("全部 Release 处理完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
