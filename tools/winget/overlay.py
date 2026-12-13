"""套用仓库自有 winget 清单模板，与 wingetcreate 导出的发布字段合并生成最终清单。

路径 B 流程（详见 ``docs/winget_publish.md``）：

1. ``wingetcreate update <PackageIdentifier> -v <version> -u <url> -o <generated>``
   从上游导出清单并计算安装包 SHA256（不带 ``--submit``）；
2. 本脚本读取 ``generated`` 安装器清单里的发布字段（版本 / URL / 哈希 / 日期），
   套用 ``templates/`` 下的仓库自有模板（描述、Tags、文档链接、安装器静态字段）；
3. 写出四份最终清单到 ``--out`` 目录，供本地 ``winget validate`` 校验后推送 fork 分支。

边界：

- 模板是 locale / 静态安装器字段的唯一事实来源；脚本不回写模板；
- 发布字段只从 ``generated`` 清单提取，模板内以 ``{{PLACEHOLDER}}`` 占位；
- ``Icons`` 等受限字段在发布者验证通过前不得出现在模板中。

只依赖标准库。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PLACEHOLDER_RE = re.compile(r"\{\{([A-Za-z0-9_]+)\}\}")
SHA256_RE = re.compile(r"^[0-9A-Fa-f]{64}$")

# 模板文件名（不含 .tpl）→ 模板名
TEMPLATE_FILES = {
    "version": "YanMing-lxb.PyTeXMK.yaml.tpl",
    "installer": "YanMing-lxb.PyTeXMK.installer.yaml.tpl",
    "en-US": "YanMing-lxb.PyTeXMK.locale.en-US.yaml.tpl",
    "zh-CN": "YanMing-lxb.PyTeXMK.locale.zh-CN.yaml.tpl",
}

# 模板名 → 输出清单文件名后缀
OUTPUT_SUFFIX = {
    "version": ".yaml",
    "installer": ".installer.yaml",
    "en-US": ".locale.en-US.yaml",
    "zh-CN": ".locale.zh-CN.yaml",
}

# 模板中占位符取值为空时整行删除（当前仅 ReleaseDate 可能缺失）
EMPTY_DROP_KEYS = {"ReleaseDate"}

REQUIRED_INSTALLER_FIELDS = ("PackageVersion", "InstallerUrl", "InstallerSha256")


def _strip_comment(line: str) -> str:
    return line.split("#", 1)[0]


def extract_installer_fields(generated_dir: Path, package_id: str) -> dict[str, str]:
    """从 wingetcreate 导出的安装器清单提取发布字段（兼容扁平/嵌套目录）。"""
    candidates = list(generated_dir.rglob(f"{package_id}.installer.yaml"))
    if not candidates:
        raise SystemExit(f"未在生成目录找到安装器清单: {generated_dir}")
    installer = candidates[0]

    fields: dict[str, str] = {}
    for raw in installer.read_text(encoding="utf-8").splitlines():
        line = _strip_comment(raw).strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip().strip('"')
        if key in {*REQUIRED_INSTALLER_FIELDS, "ReleaseDate"}:
            fields[key] = value

    missing = [key for key in REQUIRED_INSTALLER_FIELDS if not fields.get(key)]
    if missing:
        raise SystemExit(f"生成清单缺少发布字段: {', '.join(missing)}")
    if not SHA256_RE.match(fields["InstallerSha256"]):
        raise SystemExit(f"InstallerSha256 不是 64 位十六进制: {fields['InstallerSha256']}")
    return fields


def render(template: str, values: dict[str, str]) -> str:
    """替换模板占位符；空占位符所在行整行删除；残留占位符直接报错。"""
    out_lines: list[str] = []
    for raw in template.splitlines():
        placeholders = PLACEHOLDER_RE.findall(raw)
        if not placeholders:
            out_lines.append(raw)
            continue

        rendered = raw
        for key in placeholders:
            if key in EMPTY_DROP_KEYS:
                rendered = rendered.replace("{{" + key + "}}", values.get(key, ""))
                continue
            if not values.get(key):
                raise SystemExit(f"模板存在未解析占位符: {raw}")
            rendered = rendered.replace("{{" + key + "}}", values[key])

        if any(key in EMPTY_DROP_KEYS for key in placeholders) and rendered.strip().endswith(":"):
            continue
        if "{{" in rendered:
            raise SystemExit(f"模板存在未解析占位符: {rendered}")
        out_lines.append(rendered)

    return "\n".join(out_lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="套用仓库模板生成 winget 清单")
    parser.add_argument("--generated", required=True, type=Path, help="wingetcreate -o 导出目录")
    parser.add_argument("--templates", required=True, type=Path, help="仓库模板目录")
    parser.add_argument("--out", required=True, type=Path, help="最终清单输出目录")
    parser.add_argument("--package-id", default="YanMing-lxb.PyTeXMK")
    args = parser.parse_args(argv)

    fields = extract_installer_fields(args.generated, args.package_id)
    values = dict(fields)

    args.out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for kind, tpl_name in TEMPLATE_FILES.items():
        tpl_path = args.templates / tpl_name
        if not tpl_path.is_file():
            raise SystemExit(f"模板缺失: {tpl_path}")
        rendered = render(tpl_path.read_text(encoding="utf-8"), values)
        out_path = args.out / f"{args.package_id}{OUTPUT_SUFFIX[kind]}"
        out_path.write_text(rendered, encoding="utf-8", newline="\n")
        written.append(out_path)

    installer_text = (args.out / f"{args.package_id}.installer.yaml").read_text(encoding="utf-8")
    if "ArchiveBinariesDependOnPath" in installer_text:
        raise SystemExit("安装器清单仍含 ArchiveBinariesDependOnPath（应从模板移除）")
    if "PortableCommandAlias: pytexmk" not in installer_text:
        raise SystemExit("安装器清单缺少 PortableCommandAlias: pytexmk")

    for path in written:
        text = path.read_text(encoding="utf-8")
        if "{{" in text:
            raise SystemExit(f"输出仍含未解析占位符: {path}")
        if "locale" in path.name and "Description:" not in text:
            raise SystemExit(f"locale 清单缺少 Description: {path}")

    print("已生成 winget 清单:")
    for path in written:
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
