"""一键打包：PyInstaller 目录版 + 运行自检 + 便携版 ZIP + Inno Setup 安装包。

构建在临时子目录完成，成功后再发布到 dist/SelectGo；不主动删除旧目录，
避免受管环境回收站不可用导致清理失败（旧版本会移到 build/previous-*）。
若 dist/SelectGo 正被运行中的旧版本占用，不打断该进程，本次产物改放到
dist/SelectGo-<版本号>/。

安装版通过 Inno Setup（ISCC.exe）生成 dist/SelectGo-Setup-<版本号>.exe：
按用户级安装到 %LOCALAPPDATA%\Programs\SelectGo，无需管理员权限。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from selectgo import __version__  # noqa: E402

DIST_ROOT = ROOT / "dist"
DIST_DIR = DIST_ROOT / "SelectGo"
ZIP_PATH = DIST_ROOT / f"SelectGo-v{__version__}-win64-portable.zip"
SETUP_PATH = DIST_ROOT / f"SelectGo-Setup-{__version__}.exe"


def find_iscc() -> Path | None:
    """查找 Inno Setup 6 编译器 ISCC.exe。"""
    candidates = [
        os.environ.get("ISCC", ""),
        shutil.which("ISCC") or "",
        shutil.which("iscc") or "",
        str(Path.home() / "AppData" / "Local" / "Programs" / "Inno Setup 6" / "ISCC.exe"),
        r"C://Program Files (x86)//Inno Setup 6//ISCC.exe",
        r"C://Program Files//Inno Setup 6//ISCC.exe",
    ]
    for item in candidates:
        if item and Path(item).is_file():
            return Path(item)
    return None


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    print(">", " ".join(cmd))
    return subprocess.run(cmd, cwd=str(ROOT), **kwargs)


def _publish(new_dist: Path, stamp: str) -> Path:
    """把新构建发布到 dist/SelectGo；目录被占用时退回到带版本号的目录。"""
    DIST_ROOT.mkdir(parents=True, exist_ok=True)
    fallback_reason = ""
    if DIST_DIR.exists():
        previous = ROOT / "build" / f"previous-SelectGo-{stamp}"
        try:
            os.replace(DIST_DIR, previous)
            print("旧版本已移至", previous)
        except PermissionError as exc:
            fallback_reason = f"旧目录正被运行中的程序占用（{exc.winerror}）"

    if not fallback_reason:
        try:
            os.replace(new_dist, DIST_DIR)
            return DIST_DIR
        except PermissionError as exc:
            fallback_reason = f"目标目录无法替换（{exc.winerror}）"

    fallback_dir = DIST_ROOT / f"SelectGo-{__version__}"
    if fallback_dir.exists():
        try:
            os.replace(fallback_dir, ROOT / "build" / f"previous-SelectGo-{__version__}-{stamp}")
        except PermissionError:
            fallback_dir = DIST_ROOT / f"SelectGo-{__version__}-{stamp}"
    os.replace(new_dist, fallback_dir)
    print(f"注意：{fallback_reason}；未结束该进程，本次新版输出到 {fallback_dir}")
    return fallback_dir


def main() -> int:
    py = sys.executable
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    staging = ROOT / "build" / f"stage-{stamp}"
    stage_dist = staging / "dist"
    stage_work = staging / "work"
    stage_dist.mkdir(parents=True, exist_ok=True)

    print("[1/4] PyInstaller 打包到临时目录")
    result = run(
        [
            py,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            str(stage_dist),
            "--workpath",
            str(stage_work),
            "SelectGo.spec",
        ]
    )
    new_dist = stage_dist / "SelectGo"
    if result.returncode != 0 or not (new_dist / "SelectGo.exe").is_file():
        print("打包失败：", result.returncode)
        return 1

    print("[2/4] 发布 dist/SelectGo（被占用时退回 dist/SelectGo-<版本号>）")
    final_dir = _publish(new_dist, stamp)
    exe_path = final_dir / "SelectGo.exe"

    print("[3/4] 打包后自检（--diagnose）")
    report_path = staging / "diagnose.json"
    diag_env = dict(os.environ)
    diag_env["SELECTGO_CONFIG_DIR"] = tempfile.mkdtemp(prefix="selectgo-diagnose-", dir=str(staging))
    diag = subprocess.run(
        [str(exe_path), "--diagnose", str(report_path)],
        cwd=str(final_dir),
        env=diag_env,
        timeout=60,
    )
    if diag.returncode != 0 or not report_path.is_file():
        print("自检失败：未生成报告（退出码", diag.returncode, "）")
        return 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("frozen"):
        print("自检失败：frozen 不为 true")
        return 1
    if report.get("version") != __version__:
        print("自检失败：报告版本与源码版本不一致")
        return 1
    if not report.get("uia", {}).get("ok"):
        print("警告：UI Automation 在自检环境不可用（真实桌面环境通常可用；打包版本仍可回退剪贴板取词）")

    print("[4/5] 生成绿色便携版 ZIP")
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(final_dir.rglob("*")):
            if path.is_file():
                arc = Path("SelectGo") / path.relative_to(final_dir)
                zf.write(path, arc.as_posix())
    size_mb = ZIP_PATH.stat().st_size / 1024 / 1024
    print(f"便携包：{ZIP_PATH}（{size_mb:.1f} MB）")

    print("[5/5] 生成安装版（Inno Setup）")
    iscc = find_iscc()
    if iscc is None:
        print("安装版打包失败：未找到 Inno Setup 6 编译器 ISCC.exe（可安装 Inno Setup 或设置环境变量 ISCC）。")
        return 1
    iss = ROOT / "installer" / "SelectGo.iss"
    result = run(
        [
            str(iscc),
            f"/DMyAppVersion={__version__}",
            f"/DMyAppSourceDir={final_dir}",
            f"/DMyOutputDir={DIST_ROOT}",
            str(iss),
        ]
    )
    if result.returncode != 0 or not SETUP_PATH.is_file():
        print("安装版打包失败：ISCC 返回", result.returncode)
        return 1
    setup_mb = SETUP_PATH.stat().st_size / 1024 / 1024
    print(f"完成：{exe_path}")
    print(f"安装包：{SETUP_PATH}（{setup_mb:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
