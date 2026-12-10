import argparse
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.config import PROJECT_NAME, ROOT_DIR, __version__
from shared.utils import console

# 发布包多花约 0.2–0.5 秒，换取约 2%–4% 的体积下降；解压兼容性不变。
COMPRESS_LEVEL = 9


def get_executable_name(platform: str) -> str:
    if platform == "windows":
        return f"{PROJECT_NAME}.exe"
    return PROJECT_NAME


def missing_runtime_member(platform: str, internal_dir: Path) -> str | None:
    """按平台检查 onedir 的关键运行时文件，返回缺失项描述；完整时返回 None。"""
    if not (internal_dir / "base_library.zip").is_file():
        return "base_library.zip"

    if platform == "windows":
        if any(internal_dir.glob("python3*.dll")):
            return None
        return "python3*.dll"

    if platform == "linux":
        if any(internal_dir.glob("libpython*.so*")):
            return None
        return "libpython*.so*"

    # macOS onedir 可能是 libpython*.dylib，也可能是 Python.framework / Python
    # 启动器；两种布局都接受，但 base_library.zip 仍然必须有。
    if any(internal_dir.glob("libpython*.dylib")) or (internal_dir / "Python").exists():
        return None
    return "libpython*.dylib 或 Python"


def format_size(size_bytes: int) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} TB"


def zip_release(platform: str, arch: str = "x64") -> bool:
    dist_dir = ROOT_DIR / "dist" / PROJECT_NAME
    zip_name = f"pytexmk-{__version__}-{platform}-{arch}.zip"
    zip_path = ROOT_DIR / zip_name
    staging_dir = ROOT_DIR / "staging_release"
    staging_app_dir = staging_dir / PROJECT_NAME

    console.rule(f"[bold]📦 发布打包 - {platform}-{arch}[/]")

    console.print("正在验证 dist 目录...", style="status")
    if not dist_dir.exists():
        console.print(f"✗ dist 目录不存在: {dist_dir}", style="error")
        return False
    console.print(f"✓ dist 目录已确认: {dist_dir}", style="success")

    console.print("正在验证可执行文件...", style="status")
    exe_name = get_executable_name(platform)
    exe_path = dist_dir / exe_name
    if not exe_path.exists():
        console.print(f"✗ 可执行文件不存在: {exe_path}", style="error")
        return False
    if exe_path.stat().st_size == 0:
        console.print(f"✗ 可执行文件为空: {exe_path}", style="error")
        return False
    console.print(f"✓ 可执行文件已确认: {exe_path}", style="success")

    # onedir 契约：exe 只是启动器，解释器与标准库归档在 _internal 里。缺了它 zip
    # 仍然能压出来，但用户一运行就报错，所以必须在发布前拒绝，而不是等 smoke。
    internal_dir = dist_dir / "_internal"
    if not internal_dir.is_dir():
        console.print(f"✗ 缺少运行时目录（onedir 布局）：{internal_dir}", style="error")
        return False
    missing_runtime = missing_runtime_member(platform, internal_dir)
    if missing_runtime:
        console.print(
            f"✗ _internal 缺少 {platform} 运行时文件：{missing_runtime}",
            style="error",
        )
        return False
    console.print("✓ 运行时目录已确认: _internal", style="success")

    console.print("正在清理旧文件...", style="status")
    if zip_path.exists():
        zip_path.unlink()
        console.print(f"已删除旧的压缩包: {zip_path}", style="info")
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
        console.print(f"已删除旧的临时目录: {staging_dir}", style="info")
    console.print("✓ 清理完成", style="success")

    console.print("正在创建临时目录...", style="status")
    staging_app_dir.mkdir(parents=True, exist_ok=True)
    console.print(f"✓ 临时目录已创建: {staging_app_dir}", style="success")

    console.print("正在复制文件...", style="status")
    shutil.copytree(dist_dir, staging_app_dir, dirs_exist_ok=True)
    console.print("✓ 文件复制完成", style="success")

    console.print("正在创建压缩包...", style="status")
    with zipfile.ZipFile(
        zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=COMPRESS_LEVEL
    ) as zf:
        for file_path in staging_app_dir.rglob("*"):
            if file_path.is_file():
                arcname = file_path.relative_to(staging_dir)
                zf.write(file_path, arcname)
    console.print(f"✓ 压缩包已创建: {zip_path}", style="success")

    console.print("正在清理临时目录...", style="status")
    shutil.rmtree(staging_dir)
    console.print("✓ 临时目录已删除", style="success")

    file_size = zip_path.stat().st_size
    console.print("\n🎉 发布打包成功！", style="success")
    console.print(f"压缩包路径: {zip_path}", style="info")
    console.print(f"文件大小: {format_size(file_size)}", style="info")

    return True


def main():
    parser = argparse.ArgumentParser(description=f"PyTeXMK 发布打包工具 v{__version__}")
    parser.add_argument("platform", choices=["linux", "windows", "macos"], help="目标平台")
    parser.add_argument(
        "--arch",
        choices=["x64", "arm64"],
        default="x64",
        help="目标架构（默认 x64；macOS 产物为 arm64）",
    )
    args = parser.parse_args()

    try:
        success = zip_release(args.platform, args.arch)
        if not success:
            sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n⚠️ 用户中断操作 (Ctrl+C)，程序已终止", style="warning")
        sys.exit(1)
    except BaseException as e:
        if isinstance(e, SystemExit):
            raise
        console.print("\n💥 发生未知异常！", style="error")
        console.print(f"异常类型: {type(e).__name__}", style="error")
        console.print(f"异常内容: {e!s}", style="error")
        console.print_exception()
        sys.exit(1)


if __name__ == "__main__":
    main()
