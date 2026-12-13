"""函数内 import 分类白名单。

函数内 import 不是常规写法，只允许四类原因：可选重依赖、CLI 延迟分派、
平台/环境延迟初始化、以及为打断 core 内部循环依赖。新增一处必须在
``ALLOWLIST`` 登记文件、函数、模块、分类和原因；白名单过期同样失败。
"""

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "pytexmk"

CATEGORIES = {
    "optional": "可选第三方依赖，缺失或未用到时不应在导入期加载",
    "cli-dispatch": "CLI 入口/子命令延迟分派，避免启动期拉起全部重依赖",
    "platform": "标准库或平台环境能力，延迟到实际执行路径再初始化",
    "cycle-break": "core 内部延迟导入，避免模块级循环依赖或保留替换点",
}

#: (相对文件, 函数限定名, 模块) -> (分类, 原因)
ALLOWLIST: dict[tuple[str, str, str], tuple[str, str]] = {
    ("__init__.py", "main", "base.version"): (
        "cli-dispatch", "版本快速路径必须先于 CLI 重依赖加载",
    ),
    ("__init__.py", "main", "cli.__main__"): (
        "cli-dispatch", "根包入口延迟加载 CLI，保持薄壳",
    ),
    ("__init__.py", "__getattr__", "importlib"): (
        "platform", "惰性属性转发按需加载标准库",
    ),
    ("cli/__main__.py", "_print_version_and_return", "base.version"): (
        "cli-dispatch", "版本查询早退，避免拉起 argparse/rich",
    ),
    ("cli/__main__.py", "main", "cli.cli_args"): (
        "cli-dispatch", "解析器延迟到版本快速路径之后",
    ),
    ("cli/__main__.py", "main", "cli.workflow"): (
        "cli-dispatch", "工作流延迟加载",
    ),
    ("cli/__main__.py", "main", "cli.batch_worker"): (
        "cli-dispatch", "批量子进程入口按标记加载",
    ),
    ("cli/__main__.py", "main", "base.i18n"): (
        "platform", "中断出口再初始化本地化",
    ),
    ("cli/__main__.py", "main", "base.console"): (
        "platform", "中断出口再初始化终端",
    ),
    ("cli/batch_worker.py", "_worker_execute", "cli.cli_args"): (
        "cli-dispatch", "worker 子进程复用父进程参数解析",
    ),
    ("cli/batch_worker.py", "_worker_execute", "cli.workflow"): (
        "cli-dispatch", "worker 子进程复用父进程工作流",
    ),
    ("cli/cli_early.py", "handle", "cli.inspect"): (
        "cli-dispatch", "早退出配置展示按需加载",
    ),
    ("cli/diagnostics_view.py", "_render_groups", "pytexlogs"): (
        "optional", "诊断汇总渲染依赖可选 pytexlogs",
    ),
    ("cli/diagnostics_view.py", "_print_groups_colored", "pytexlogs"): (
        "optional", "彩色分组渲染依赖可选 pytexlogs",
    ),
    ("cli/diagnostics_view.py", "_print_footer", "pytexlogs"): (
        "optional", "页脚文本依赖可选 pytexlogs",
    ),
    ("cli/diagnostics_view.py", "render_diagnostics_notice", "pytexlogs"): (
        "optional", "诊断提示文案依赖可选 pytexlogs 的 format_diagnostic_notice",
    ),
    ("cli/inspect.py", "show_config", "json"): (
        "platform", "只在展示合并配置时序列化 JSON",
    ),
    ("cli/pack.py", "run_submission_validation", "core.submission"): (
        "cli-dispatch", "打包入口延迟导入，保留测试替换点并减轻启动负担",
    ),
    ("cli/pack_view.py", "_render_success_panel", "core.submission"): (
        "cli-dispatch", "成功面板按需取投稿包计数与警告工具",
    ),
    ("cli/workflow.py", "_handle_readonly", "cli.cli_report"): (
        "cli-dispatch", "报告子命令按 -r 分派",
    ),
    ("cli/workflow.py", "_handle_readonly", "cli.inspect"): (
        "cli-dispatch", "解释子命令按 -e 分派",
    ),
    ("core/delivery/delivery_reuse.py", "current_build_key", "base.version"): (
        "cycle-break", "构建键延迟读取版本，避免交付模块导入期耦合",
    ),
    ("core/delivery/delivery_reuse.py", "current_build_key", "core.engine.runner"): (
        "cycle-break", "延迟导入命令指纹函数并保留测试替换点",
    ),
    ("core/reporting/diagnostics.py", "_run_pipeline", "pytexlogs"): (
        "optional", "诊断管线依赖可选 pytexlogs",
    ),
    ("core/reporting/diagnostics.py", "_default_report_path", "pytexlogs"): (
        "optional", "报告文件名模板由可选 pytexlogs 的 REPORT_FILENAME_TEMPLATE 维护",
    ),
    ("core/reporting/pytexlogs_config.py", "project_config_kwargs", "pytexlogs"): (
        "optional", "项目配置注入依赖可选 pytexlogs 的配置入口",
    ),
    ("core/reporting/pytexlogs_config.py", "_locate_config", "pytexlogs"): (
        "optional", "配置文件定位依赖可选 pytexlogs 的 find_config_file",
    ),
    ("core/reporting/pytexlogs_config.py", "_fingerprint", "pytexlogs"): (
        "optional", "配置指纹依赖可选 pytexlogs 的 config_fingerprint",
    ),
    ("core/reporting/diagnostics.py", "generate_report_from_latest_log", "pytexlogs"): (
        "optional", "编排写盘入口依赖可选 pytexlogs 的 run_persisted_report",
    ),
    ("core/reporting/diagnostics.py", "_version_string", "base.version"): (
        "optional", "版本元数据失败时回退 unknown",
    ),
    ("core/reporting/diagnostics.py", "_by_level", "pytexlogs"): (
        "optional", "等级枚举由可选 pytexlogs 的 LogLevel 提供",
    ),
    ("core/reporting/diagnostics.py", "analyze_failure", "pytexlogs"): (
        "optional", "失败分桶等级枚举由可选 pytexlogs 提供",
    ),
    ("core/reporting/diagnostics.py", "analyze_summary", "pytexlogs"): (
        "optional", "成功分桶等级枚举由可选 pytexlogs 提供",
    ),
    ("core/reporting/diagnostics.py", "_entry_hint", "pytexlogs"): (
        "optional", "修复建议由可选 pytexlogs 提供",
    ),
    ("core/reporting/diagnostics.py", "_issues_for", "pytexlogs"): (
        "optional", "issue 视图由可选 pytexlogs 的 report_to_issues 提供",
    ),
    ("core/reporting/reports.py", "_load_report", "pytexlogs"): (
        "optional", "报告回读依赖可选 pytexlogs 的 load_report",
    ),
    ("core/reporting/reports.py", "_hint_for", "pytexlogs"): (
        "optional", "报告建议由可选 pytexlogs 提供",
    ),
    ("core/reporting/reports.py", "export_report", "pytexlogs"): (
        "optional", "Markdown 导出异常分类依赖可选 pytexlogs 的错误类型",
    ),
    ("core/reporting/reports.py", "_level_key", "pytexlogs"): (
        "optional", "等级顺序由可选 pytexlogs 的 LEVEL_ORDER 提供",
    ),
    ("core/reporting/reports.py", "write_markdown_report_from_json", "pytexlogs"): (
        "optional", "等级标签由可选 pytexlogs 的 LEVEL_LABEL 提供",
    ),
    ("core/submission/collect.py", "read_rounds", "pytexlogs"): (
        "optional", "共享状态轮数经可选 pytexlogs 的 ProjectStateStore 读取",
    ),
    ("core/submission/collect.py", "_infer_engine_from_log", "pytexlogs"): (
        "optional", "引擎嗅探依赖可选 pytexlogs 的 sniff_tex_engine",
    ),
    ("core/submission/collect.py", "_infer_engine_from_log", "core.project"): (
        "cycle-break", "引擎展示名规范化延迟复用项目名规范化",
    ),
    ("core/submission/collect.py", "engine_mismatch_warning", "core.project"): (
        "cycle-break", "投稿包收集延迟复用项目名规范化",
    ),
    ("core/submission/verify.py", "_probe_engine", "subprocess"): (
        "platform", "只在探测引擎版本时启动子进程",
    ),
    ("core/submission/verify.py", "_run_validation_build", "contextlib"): (
        "platform", "只在验证构建时切换工作目录",
    ),
    ("core/submission/verify.py", "_run_validation_build", "core"): (
        "cycle-break", "验证器延迟导入编译引擎",
    ),
    ("core/submission/verify.py", "_validation_plan", "core.shared.plan"): (
        "cycle-break", "验证器延迟构造 BuildPlan",
    ),
    ("core/submission/verify.py", "_load_validation_evidence", "contextlib"): (
        "platform", "只在汇总验证日志时切换工作目录",
    ),
    ("core/submission/verify.py", "_load_validation_evidence", "core.reporting.diagnostics"): (
        "cycle-break", "验证器延迟分析复编摘要",
    ),
    ("io/pdf.py", "_inspect_pdf_uncached", "pypdf"): (
        "optional", "无 pypdf 时退化为 PDF 头部检查",
    ),
    ("io/pdf.py", "PdfFileOperation._repair_one", "pypdf"): (
        "optional", "PDF 结构修复依赖可选 pypdf",
    ),
}


def _relative_parts(path: Path) -> tuple[str, ...]:
    return path.relative_to(PACKAGE_ROOT).with_suffix("").parts


def _resolve_import(path: Path, node: ast.ImportFrom) -> str:
    package = list(_relative_parts(path))
    package = package[:-1]
    if node.level:
        package = package[: len(package) - (node.level - 1)]
        if node.module:
            package.extend(node.module.split("."))
        return ".".join(package)
    module = node.module or ""
    if module == "pytexmk":
        return ""
    if module.startswith("pytexmk."):
        return module[len("pytexmk.") :]
    return module


def _walk_functions(node: ast.AST, stack: list[str]):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = ".".join([*stack, child.name])
            yield name, child
            yield from _walk_functions(child, [*stack, child.name])
        elif isinstance(child, ast.ClassDef):
            yield from _walk_functions(child, [*stack, child.name])
        else:
            yield from _walk_functions(child, stack)


def _iter_imports(node: ast.AST):
    """只收集当前函数体内的 import，不重复计入嵌套函数/类。"""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            yield child
        else:
            yield from _iter_imports(child)


def _local_imports():
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(PACKAGE_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function, node in _walk_functions(tree, []):
            for child in _iter_imports(node):
                if isinstance(child, ast.ImportFrom):
                    module = _resolve_import(path, child)
                    if module:
                        yield relative, function, module, child.lineno
                else:
                    for alias in child.names:
                        module = alias.name
                        if module.startswith("pytexmk."):
                            module = module[len("pytexmk.") :]
                        yield relative, function, module, child.lineno


def test_function_local_imports_are_allowlisted():
    actual = list(_local_imports())
    unknown = [
        f"{relative}:{function} -> {module} (L{lineno})"
        for relative, function, module, lineno in actual
        if (relative, function, module) not in ALLOWLIST
    ]
    stale = [
        f"{relative}:{function} -> {module}"
        for relative, function, module in ALLOWLIST
        if (relative, function, module)
        not in {(a, b, c) for a, b, c, _ in actual}
    ]
    bad_rules = [
        f"{relative}:{function} -> {module} 分类 {category!r} 无效或原因为空"
        for (relative, function, module), (category, reason) in ALLOWLIST.items()
        if category not in CATEGORIES or not reason.strip()
    ]
    assert not unknown, "函数内 import 未登记：\n" + "\n".join(unknown)
    assert not stale, "函数内 import 白名单已过期：\n" + "\n".join(stale)
    assert not bad_rules, "函数内 import 白名单规则无效：\n" + "\n".join(bad_rules)
