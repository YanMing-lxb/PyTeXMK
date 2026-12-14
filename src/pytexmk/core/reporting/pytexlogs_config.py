"""PyTeXLogs 项目配置适配。

把 ``pytexlogs.toml`` / ``pyproject.toml`` 的 ``[tool.pytexlogs]`` 发现与加载
从诊断分析中拆出：本模块只负责读取配置并转换成 ``run_pipeline`` 参数，
不参与日志解析、摘要排版或报告写盘。

一次构建会多次调用诊断（失败摘要、成功摘要、投稿验证），批量/监听模式还会在
同一个进程里连续处理多个项目。因此这里做两件事：

* **按根目录缓存解析结果**，用配置文件的 ``(路径, mtime, size)`` 指纹失效，
  避免每轮诊断都重新走一遍父目录链并解析 TOML；
* **按根目录去重提示**，不支持字段的告警对每个项目只说一次。
"""

import logging
from pathlib import Path
from typing import Any

from pytexmk.base.i18n import set_language

_ = set_language("diagnostics")

logger = logging.getLogger(__name__)

#: 每个项目根已经提示过的消息种类：``unsupported`` / ``lib:<文案>``。
_WARNED: dict[str, set[str]] = {}

#: 指纹三元组 ``(路径字符串, st_mtime_ns, st_size)``；无配置文件时为空指纹。
_Fingerprint = tuple[str, int, int]
_EMPTY_FINGERPRINT: _Fingerprint = ("", 0, 0)

#: 已解析配置的缓存：``(根目录, 配置文件指纹, load_config 身份) -> 关键字参数``。
#: 指纹管内容变化，``id(load_config)`` 管测试或运行期替换加载器（替换后不复用旧结果）。
_CONFIG_CACHE: dict[tuple[str, _Fingerprint, int], dict[str, Any]] = {}

#: 配置定位缓存：根目录 -> (定位到的配置文件, 该文件指纹)。命中时不再重走父目录链。
_DISCOVERY_CACHE: dict[str, tuple[Path | None, _Fingerprint]] = {}

#: 缓存条目上限：监听模式会跨很多临时工作目录，不能让缓存无限增长。
_CACHE_LIMIT = 8


def _resolve_root(root: str | Path | None) -> Path:
    """把调用方的根目录规范成绝对路径；取不到时退回当前目录。"""
    try:
        return Path(root).resolve() if root is not None else Path.cwd().resolve()
    except OSError:
        return Path.cwd()


def _fingerprint(path: Path | None) -> _Fingerprint:
    """配置文件指纹：内容变了（mtime/size）就让缓存失效；无配置文件返回空指纹。"""
    from pytexlogs import config_fingerprint

    return config_fingerprint(path)


def _locate_config(root: Path) -> Path | None:
    """定位 pytexlogs 配置文件；结果按根目录缓存。

    dedicated ``pytexlogs.toml`` 优先于 ``pyproject.toml``；``pyproject.toml`` 必须
    真的含 ``[tool.pytexlogs]`` 表（库 TOML 解析判断）；遇 ``.git`` 停止。找不到
    返回 ``None``。缓存命中时不再重走父目录链。
    """
    from pytexlogs import find_config_file

    key = str(root)
    cached = _DISCOVERY_CACHE.get(key)
    if cached is not None:
        file, fp = cached
        unchanged = file is None and fp == _EMPTY_FINGERPRINT
        if file is not None and file.exists() and fp == _fingerprint(file):
            unchanged = True
        if unchanged:
            return file
    file = find_config_file(cwd=root)
    _DISCOVERY_CACHE[key] = (file, _fingerprint(file))
    while len(_DISCOVERY_CACHE) > _CACHE_LIMIT:
        _DISCOVERY_CACHE.pop(next(iter(_DISCOVERY_CACHE)))
    return file


def has_pytexlogs_config(root: str | Path | None = None) -> bool:
    """给定项目是否存在 pytexlogs 配置；发现顺序与 PyTeXLogs 保持一致。"""
    return _locate_config(_resolve_root(root)) is not None


def _warn_once(root: Path, kind: str) -> bool:
    """同一项目根的同类提示只放行一次，返回本次是否应当输出。"""
    seen = _WARNED.setdefault(str(root), set())
    if kind in seen:
        return False
    seen.add(kind)
    return True


def _warn_unsupported_fields(config, root: Path) -> None:
    """配置里存在但 pipeline 不消费的字段时提示一次，避免误以为已生效。

    字段口径由库 :meth:`Config.unsupported_fields` 维护，本模块不再自维护白名单。
    """
    configured = config.unsupported_fields()
    if not configured:
        return
    if not _warn_once(root, "unsupported"):
        return
    logger.warning(
        _("pytexlogs 配置字段 %(fields)s 不参与 PyTeXMK 构建摘要；ignore 与摘要版式字段经库 "
          "pipeline_kwargs() 归一，severity/fail_on/baseline/预算阈值归独立 CLI 门禁解读")
        % {"fields": ", ".join(configured)},
    )


def _cache_get(
    key: tuple[str, _Fingerprint, int],
) -> dict[str, Any] | None:
    cached = _CONFIG_CACHE.get(key)
    return dict(cached) if cached is not None else None


def _cache_put(
    key: tuple[str, _Fingerprint, int], value: dict[str, Any]
) -> None:
    """写入缓存；超过上限时按插入顺序淘汰最旧的一条。"""
    _CONFIG_CACHE[key] = dict(value)
    while len(_CONFIG_CACHE) > _CACHE_LIMIT:
        _CONFIG_CACHE.pop(next(iter(_CONFIG_CACHE)))


def project_config_kwargs(root: str | Path | None = None) -> dict[str, Any]:
    """读取 pytexlogs 项目配置，折成 ``run_pipeline`` 可接收的显式入参。

    pipeline 消费的字段（``ignore`` / ``lang`` / ``width`` / ``max_entries``）由
    库 :meth:`Config.pipeline_kwargs` 归一（其中 ``ignore_specs`` 即
    :attr:`Config.ignore_specs`）；其余字段（``severity`` / ``fail_on`` /
    ``baseline`` / 预算阈值）经 :meth:`Config.unsupported_fields` 识别并提示一次，
    不在这里注入，避免“配置了但 PyTeXMK 输出没变”的假生效。配置损坏时按默认
    行为降级，不阻断构建。

    ``root`` 缺省为当前工作目录；显式传入可让调用方在切换 ``cwd`` 前后复用
    同一项目的配置，也便于缓存命中。
    """
    from pytexlogs import ConfigError, ParseError, load_config

    resolved = _resolve_root(root)
    cache_key = (
        str(resolved),
        _fingerprint(_locate_config(resolved)),
        id(load_config),
    )
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    try:
        config = load_config(cwd=resolved)
    except ConfigError as exc:
        if _warn_once(resolved, "invalid"):
            logger.warning(_("pytexlogs 项目配置非法，按默认行为诊断: %(e)s") % {"e": exc})
        # 配置内容非法是确定性的：按当前指纹缓存空结果，避免同一构建里的
        # 多次诊断反复解析同一份坏 TOML；文件一改，指纹变化自然失效。
        _cache_put(cache_key, {})
        return {}
    except (OSError, ParseError) as exc:
        if _warn_once(resolved, "load-error"):
            logger.exception(_("pytexlogs 项目配置加载异常，按默认行为诊断: %(e)s") % {"e": exc})
        return {}
    for warning in config.warnings:
        if _warn_once(resolved, f"lib:{warning}"):
            logger.warning("%s", warning)
    _warn_unsupported_fields(config, resolved)

    # 字段名 → pipeline 入参的映射表由库维护；本层不再直读 config.ignore 或自造白名单。
    kwargs: dict[str, Any] = dict(config.pipeline_kwargs())
    _cache_put(cache_key, kwargs)
    return dict(kwargs)


def _reset_warning_state() -> None:
    """清空提示与缓存状态（测试用；生产路径不应调用）。"""
    _WARNED.clear()
    _CONFIG_CACHE.clear()
    _DISCOVERY_CACHE.clear()
