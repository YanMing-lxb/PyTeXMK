"""`--watch` 轮询监视（3.1，不引入 watchdog 依赖）。

用 mtime+size 快照判断源码是否变化；每次变化后等待 400ms 去抖，避免编辑器
“先删后写”导致连续触发。轮询间隔 1s，CPU 开销可忽略。

修订点：
* **每轮都从原始调用目录重新解析目标**。`run_workflow` 会 ``os.chdir`` 到
  子项目目录，旧实现下一轮就在子项目目录里找 ``-s`` 别名，必然报“未找到子项目”；
* 快照覆盖构建依赖（图片、``.bib``、``.pytexmkrc``），不只盯 ``.tex``；
* 编译**期间**发生的保存也要被发现：编译前后各取一次快照，不一致就立刻再编，
  而不是等下一轮轮询时才看到。
"""

import contextlib
import os
import stat
import time
from pathlib import Path

from ..language import set_language
from ..layout import (
    DEPENDENCY_SUFFIXES,
    OUT_SUFFIXES,
    SOURCE_SNAPSHOT_EXCLUDED_SUFFIXES,
    SOURCE_SUFFIXES,
    WATCH_SKIP_DIRS,
)
from ..ui_theme import console
from .cli_state import WorkflowState

_ = set_language("cli_workflow")

#: 轮询监控的文件后缀：源码 + 构建依赖（图片/文献/样式），外加项目配置。
#: 只监控 .tex 会漏掉“换了一张图”“改了参考文献”这类必须重编的变化。
_MONITOR_SUFFIXES = (SOURCE_SUFFIXES | DEPENDENCY_SUFFIXES) - SOURCE_SNAPSHOT_EXCLUDED_SUFFIXES


def _snapshot(
    root: Path, excluded: frozenset[Path] = frozenset()
) -> dict[str, tuple[int, int]]:
    """记录源/依赖文件的 (mtime_ns, size)。

    轮询一秒一次，所以这份快照必须是“便宜且稳定”的：用 ``os.scandir`` 递归，
    目录项在**下降前**就被剪掉（``Build/``、``Auxiliary/``、点目录），不再像
    ``rglob("*")`` 那样先把整棵树枚举完再按路径分量过滤——那正是一次轮询
    几十毫秒的来源。``DirEntry.stat()`` 在 Windows 上直接取缓存的目录项信息，
    比 ``Path.stat()`` 少一次系统调用。
    """
    root_real = Path(os.path.realpath(root))
    excluded_keys = (
        {os.path.normcase(os.path.normpath(str(path))) for path in excluded}
        if excluded
        else set()
    )
    result: dict[str, tuple[int, int]] = {}
    pending: list[tuple[Path, str]] = [(root_real, "")]
    while pending:
        base, prefix = pending.pop()
        try:
            with os.scandir(base) as entries:
                for entry in entries:
                    try:
                        name = entry.name
                        if entry.is_dir(follow_symlinks=False):
                            if not name.startswith(".") and name not in WATCH_SKIP_DIRS:
                                pending.append((Path(entry.path), f"{prefix}{name}/"))
                            continue
                        if name != ".pytexmkrc" and os.path.splitext(name)[1].lower() not in _MONITOR_SUFFIXES:
                            continue
                        if excluded_keys and os.path.normcase(os.path.normpath(entry.path)) in excluded_keys:
                            continue
                        info = entry.stat()
                        if stat.S_ISREG(info.st_mode):
                            result[f"{prefix}{name}"] = (info.st_mtime_ns, info.st_size)
                    except OSError:
                        continue
        except OSError:
            continue
    return result


def _generated_outputs(state: WorkflowState) -> frozenset[Path]:
    """只排除实际目标产物，同一目录中的 PDF 图片仍可触发重编。"""
    name = state.output_name
    source = Path(state.auxdir if state.native_build else ".")
    outputs = {
        (folder / f"{name}{suffix}").resolve()
        for folder in (source, Path(state.outdir))
        for suffix in OUT_SUFFIXES
    }
    return frozenset(outputs)


def watch_loop(args) -> None:
    """先编译一次，然后阻塞监视；Ctrl+C 退出。"""
    from .cli_workflow import run_workflow

    args.watch = False  # 防止递归进入 watch
    root = Path.cwd()
    excluded: frozenset[Path] = frozenset()
    baseline = _snapshot(root)

    def before_build(state: WorkflowState) -> None:
        nonlocal baseline, excluded
        outputs = _generated_outputs(state)
        if outputs != excluded:
            excluded = outputs
            baseline = _snapshot(root, excluded)

    def _compile_once() -> None:
        """回到原始调用目录编译一次；失败/参数错误不终止 watch。"""
        with contextlib.chdir(root), contextlib.suppress(SystemExit):
            run_workflow(args, before_build=before_build)

    try:
        while True:
            _compile_once()
            current = _snapshot(root, excluded)
            if current != baseline:
                # 编译过程中用户又保存了文件：直接再编一轮，别等下一次轮询。
                baseline = current
                console.print("[green]" + _("编译期间检测到新的源文件变化，立即重新编译…") + "[/green]")
                continue

            console.print("[dim]" + _("监视中：修改源文件后自动重编译（Ctrl+C 退出）") + "[/dim]")
            while True:
                time.sleep(1)
                current = _snapshot(root, excluded)
                if current == baseline:
                    continue
                time.sleep(0.4)  # 去抖：等编辑器把文件写完
                settled = _snapshot(root, excluded)
                if settled == baseline:
                    continue
                baseline = settled
                console.print("[green]" + _("检测到源文件变化，重新编译…") + "[/green]")
                break
    except KeyboardInterrupt:
        console.print("[dim]" + _("已退出监视模式") + "[/dim]")
