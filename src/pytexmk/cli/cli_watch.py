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

from ..base.console import console
from ..base.i18n import set_language
from ..base.messages import print_message, suppressed_output
from ..io.layout import (
    DEPENDENCY_SUFFIXES,
    OUT_SUFFIXES,
    SOURCE_SNAPSHOT_EXCLUDED_SUFFIXES,
    SOURCE_SUFFIXES,
    WATCH_SKIP_DIRS,
)
from .state import WorkflowState

_ = set_language("cli_workflow")

#: 轮询监控的文件后缀：源码 + 构建依赖（图片/文献/样式），外加项目配置。
#: 只监控 .tex 会漏掉“换了一张图”“改了参考文献”这类必须重编的变化。
_MONITOR_SUFFIXES = (SOURCE_SUFFIXES | DEPENDENCY_SUFFIXES) - SOURCE_SNAPSHOT_EXCLUDED_SUFFIXES


def _snapshot(
    root: Path,
    excluded: frozenset[Path] = frozenset(),
    skip_dirs: frozenset[Path] = frozenset(),
) -> dict[str, tuple[int, int]]:
    """记录源/依赖文件的 (mtime_ns, size)。

    轮询一秒一次，所以这份快照必须是“便宜且稳定”的：用 ``os.scandir`` 递归，
    目录项在**下降前**就被剪掉（``Build/``、``Auxiliary/``、点目录），不再像
    ``rglob("*")`` 那样先把整棵树枚举完再按路径分量过滤——那正是一次轮询
    几十毫秒的来源。``DirEntry.stat()`` 在 Windows 上直接取缓存的目录项信息，
    比 ``Path.stat()`` 少一次系统调用。

    ``skip_dirs`` 用于全子项目 watch：根项目快照跳过各子项目目录，避免一个
    子项目保存时把根项目也误判为变化。
    """
    root_real = Path(os.path.realpath(root))
    excluded_keys = (
        {os.path.normcase(os.path.normpath(str(path))) for path in excluded}
        if excluded
        else set()
    )
    skip_keys = (
        {os.path.normcase(os.path.normpath(str(path))) for path in skip_dirs}
        if skip_dirs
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
                            if (
                                not name.startswith(".")
                                and name not in WATCH_SKIP_DIRS
                                and os.path.normcase(os.path.normpath(entry.path)) not in skip_keys
                            ):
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
    """只排除实际目标产物，同一目录中的 PDF 图片仍可触发重编。

    相对路径统一以 ``state.context.work_root`` 为基准；全子项目 watch 从根目录调用时，
    不能按父进程当前目录解析，否则子项目的 ``Auxiliary/main.pdf`` 会漏排除。
    """
    name = state.project.output_name
    base = Path(state.context.work_root) if getattr(state.context, "work_root", None) else Path.cwd()

    def absolute(path: Path) -> Path:
        return path if path.is_absolute() else base / path

    source = absolute(Path(state.project.auxdir if state.build.native_build else "."))
    outputs = {
        (folder / f"{name}{suffix}").resolve()
        for folder in (source, absolute(Path(state.project.outdir)))
        for suffix in OUT_SUFFIXES
    }
    return frozenset(outputs)


def _file_stamp(path: Path):
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


def _compile_watch_target(
    args,
    name: str,
    alias,
    document,
    root: Path,
    quiet: bool,
    runner,
    child_factory,
) -> tuple[bool, object | None]:
    """编译一个监视目标；失败不抛出，交给下一轮重试。"""
    child = child_factory(args, alias=alias, document=document)
    print_message(
        _("子项目 · %(name)s") % {"name": name} if alias else name, "running"
    )
    with contextlib.chdir(root), suppressed_output(quiet):
        try:
            runner(child)
        except SystemExit as exc:
            return int(exc.code or 0) == 0, getattr(child, "_batch_state", None)
        except Exception:
            return False, getattr(child, "_batch_state", None)
    return True, getattr(child, "_batch_state", None)


def _watch_entry(name: str, alias, state, ok: bool, root: Path) -> dict:
    base = (
        Path(state.context.work_root).resolve()
        if state is not None and getattr(state.context, "work_root", None)
        else (root / alias).resolve() if alias else root
    )
    return {
        "name": name,
        "root": base,
        "state": state,
        "excluded": _generated_outputs(state) if state is not None else frozenset(),
        "baseline": {},
        "ok": ok,
    }


def _watch_skip_dirs(infos: dict, key) -> frozenset[Path]:
    own = infos[key]["root"]
    return frozenset(
        info["root"]
        for other, info in infos.items()
        if other != key and info["root"] != own
    )


def _watch_snapshot_all(infos: dict) -> dict:
    return {
        key: _snapshot(info["root"], info["excluded"], _watch_skip_dirs(infos, key))
        for key, info in infos.items()
    }


def _apply_watch_change(key, info: dict, before: dict, compile_target, infos: dict) -> None:
    """重编一个变化目标并更新其基线；编译期间又保存时保留旧基线。"""
    ok, state = compile_target(info["name"], key)
    if state is not None:
        info["state"] = state
        if getattr(state.context, "work_root", None):
            info["root"] = Path(state.context.work_root).resolve()
        info["excluded"] = _generated_outputs(state)
    after = _snapshot(info["root"], info["excluded"], _watch_skip_dirs(infos, key))
    # 编译期间又保存了文件：保留旧基线，让下一轮立即再编；
    # 编译失败同样保留旧基线，避免同一错误每秒重试。
    info["baseline"] = after if ok and after == before else before
    info["ok"] = ok


def watch_all_subprojects(
    args,
    targets,
    document,
    root: Path,
    *,
    runner,
    child_factory,
) -> None:
    """``-ap -w``：先编译全部目标，之后只重编发生源文件变化的项目。

    每个子项目各自维护快照；根项目快照跳过子项目目录，避免子项目保存时误触发
    根项目。编译失败不退出监视，下一次源文件变化会重新尝试。
    """
    root = root.resolve()
    quiet = not bool(getattr(args, "verbose", False))
    if int(getattr(args, "jobs", 1) or 1) > 1:
        console.print(
            "[dim]" + _("watch 模式逐项目监听；--jobs 仅用于一次性 -ap 批量编译") + "[/dim]"
        )

    def _compile(name, alias):
        return _compile_watch_target(
            args, name, alias, document, root, quiet, runner, child_factory
        )

    print_message(_("开始批量编译 · %(n)s 项") % {"n": len(targets)}, "additional")
    infos = {}
    for name, alias in targets:
        ok, state = _compile(name, alias)
        infos[alias] = _watch_entry(name, alias, state, ok, root)

    for key, info in infos.items():
        info["baseline"] = _snapshot(info["root"], info["excluded"], _watch_skip_dirs(infos, key))

    config_path = root / ".pytexmkrc"
    config_stamp = _file_stamp(config_path)
    console.print("[dim]" + _("监视中：修改源文件后自动重编译（Ctrl+C 退出）") + "[/dim]")

    try:
        while True:
            time.sleep(1)
            current = _watch_snapshot_all(infos)
            observed_config_stamp = _file_stamp(config_path)
            config_changed = observed_config_stamp != config_stamp
            changed = [
                key for key, snapshot in current.items() if snapshot != infos[key]["baseline"]
            ]
            if not changed and not config_changed:
                continue

            time.sleep(0.4)  # 去抖：等编辑器把文件写完
            settled = _watch_snapshot_all(infos)
            if not config_changed:
                changed = [
                    key for key in changed if settled[key] != infos[key]["baseline"]
                ]
                if not changed:
                    continue
            else:
                changed = list(infos)

            for key in changed:
                _apply_watch_change(key, infos[key], settled[key], _compile, infos)

            if config_changed:
                # 用检测到变化时的快照，而不是循环末尾的最新值：如果配置在
                # 编译期间又变了，下一轮仍要能发现。
                config_stamp = observed_config_stamp
    except KeyboardInterrupt:
        console.print("[dim]" + _("已退出监视模式") + "[/dim]")


def watch_loop(args, *, runner) -> None:
    """先编译一次，然后阻塞监视；Ctrl+C 退出。"""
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
        try:
            with contextlib.chdir(root):
                runner(args, before_build=before_build)
        except SystemExit:
            # argparse / 业务层用 SystemExit 表达“本次不继续”，watch 仍保留。
            return
        except OSError as exc:
            # 项目目录被删除、重命名，或 runner 内部的临时文件系统错误：
            # 单次监视不能因此整体退出。
            console.print("[yellow]" + _("监视编译发生文件系统错误: ") + str(exc) + "[/yellow]")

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
