"""配置校验：把合并后的配置逐键比对内置默认值，收集未知键、类型与取值错误。

只做纯校验，不打印、不重载；编译路径用 ``strict=False`` 只拦会让运行期崩溃的问题。
"""

from typing import Any

from pytexmk.base.i18n import set_language
from pytexmk.config.loader import DEFAULT_CONFIG

_ = set_language("cli_workflow")


def _walk(
    default: Any, current: Any, path: str, errors: list[str], *, strict: bool = True
) -> None:
    """递归对比默认配置，收集未知键与类型错误。"""
    if isinstance(default, dict) and isinstance(current, dict):
        for key, value in current.items():
            if key not in default:
                if strict:
                    errors.append(
                        _("%(path)s.%(key)s: 未知配置项") % {"path": path, "key": key}
                    )
                continue
            _walk(
                default[key],
                value,
                f"{path}.{key}" if path else key,
                errors,
                strict=strict,
            )
        return
    if isinstance(default, bool) and not isinstance(current, bool):
        errors.append(
            _("%(path)s: 期望布尔值，实际 %(type)s")
            % {"path": path, "type": type(current).__name__}
        )
    elif isinstance(default, dict) and not isinstance(current, dict):
        errors.append(
            _("%(path)s: 期望配置段（表），实际 %(type)s")
            % {"path": path, "type": type(current).__name__}
        )
    elif (
        not isinstance(default, bool)
        and isinstance(default, (int, float))
        and (isinstance(current, bool) or not isinstance(current, (int, float)))
    ):
        # bool 是 int 的子类：默认值是数字时，`max_extra_compilations = true`
        # 这种"布尔冒充数字"必须报错，否则 int(True)=1 会静默改小轮次上限。
        errors.append(
            _("%(path)s: 期望数字，实际 %(type)s")
            % {"path": path, "type": type(current).__name__}
        )
    elif isinstance(default, str) and not isinstance(current, str):
        errors.append(
            _("%(path)s: 期望字符串，实际 %(type)s")
            % {"path": path, "type": type(current).__name__}
        )
    elif isinstance(default, list) and not isinstance(current, list):
        errors.append(
            _("%(path)s: 期望列表，实际 %(type)s")
            % {"path": path, "type": type(current).__name__}
        )


_SWITCH_VALUES = {"auto", "true", "false", "1", "0", "yes", "no", "on", "off"}
_INTERACTION_VALUES = {
    "",
    "batchmode",
    "nonstopmode",
    "scrollmode",
    "errorstopmode",
}


def _check_build_semantics(build: object, errors: list[str]) -> None:
    if not isinstance(build, dict):
        return
    for key, allowed in (
        ("native", _SWITCH_VALUES),
        ("shell_escape", _SWITCH_VALUES),
        ("interaction", _INTERACTION_VALUES),
    ):
        value = str(build.get(key, "")).lower()
        if value not in allowed:
            errors.append(
                _("build.%(key)s: 不支持取值 %(value)r，可选 %(allowed)s")
                % {"key": key, "value": build.get(key), "allowed": sorted(allowed)}
            )
    extra = build.get("extra_args", [])
    if isinstance(extra, list) and any(not isinstance(item, str) for item in extra):
        errors.append(_("build.extra_args: 列表元素必须全部是字符串"))


def _check_index_semantics(index_cfg: object, errors: list[str]) -> None:
    if not isinstance(index_cfg, dict):
        return
    tool = str(index_cfg.get("glossaries_tool", "makeindex")).lower()
    if tool not in {"makeindex", "makeglossaries"}:
        errors.append(
            _(
                "index.glossaries_tool: 不支持取值 %(value)r，"
                "可选 ['makeindex', 'makeglossaries']"
            )
            % {"value": index_cfg.get("glossaries_tool")}
        )


def _check_subproject_semantics(subprojects: object, errors: list[str]) -> None:
    if subprojects is not None and not isinstance(subprojects, dict):
        errors.append(
            _("subprojects: 期望配置段（表），实际 %(type)s")
            % {"type": type(subprojects).__name__}
        )
        return
    if not isinstance(subprojects, dict):
        return
    for name, value in subprojects.items():
        if isinstance(value, str):
            if not value.strip():
                errors.append(
                    _("subprojects.%(name)s: 路径不能为空") % {"name": name}
                )
            continue
        if isinstance(value, dict) and any(
            isinstance(value.get(key), str) and value.get(key)
            for key in ("path", "root", "dir")
        ):
            continue
        errors.append(
            _(
                "subprojects.%(name)s: 期望相对路径字符串或带 path 的表，"
                "实际 %(type)s"
            )
            % {"name": name, "type": type(value).__name__}
        )


def _semantic(config: dict, errors: list[str]) -> None:
    """检查字符串枚举类配置的合法取值。

    配置段本身类型错误时 ``_walk`` 已经记过错误；这里只跳过语义检查，
    不能让 ``build.get``/``index_cfg.get`` 抛 AttributeError 把校验流程打断。
    """
    _check_build_semantics(config.get("build"), errors)
    # 段类型错误已由 _walk 报告；这里不再拿空字典补跑语义检查，避免同一个
    # 问题衍生出三条“不支持取值 None”的噪声。
    _check_index_semantics(config.get("index"), errors)
    # [subprojects] 是动态清单，但每个值的类型仍是契约：字符串路径，或带
    # path/root/dir 的表；写成数字/布尔会在 -s 解析时静默失效，必须在这里拒绝。
    _check_subproject_semantics(config.get("subprojects"), errors)


def config_errors(
    config: dict, load_errors: dict | None = None, *, strict: bool = True
) -> list[str]:
    """返回配置错误清单；不打印、不重载配置。

    编译路径用 ``strict=False`` 只检查会让运行期崩溃的结构/类型问题，未知键
    （例如旧版遗留的 ``[main]`` 段）不阻断编译。
    """
    errors: list[str] = []
    for path, reason in (load_errors or {}).items():
        errors.append(
            _("%(path)s: 配置无法解析（%(reason)s）") % {"path": path, "reason": reason}
        )
    # [subprojects] 是动态清单（由 -ls / 手写维护），不属于固定配置 schema
    stable = {key: value for key, value in config.items() if key != "subprojects"}
    _walk(DEFAULT_CONFIG, stable, "", errors, strict=strict)
    _semantic(config, errors)
    return errors
