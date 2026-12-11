"""项目身份域的公开入口。

主文件判定、项目解析与预检实现都在同包子模块里；这里只导出跨域稳定的公开名。
"""

from .project import MainFileOperation, MainFileSelection, standardize_name

__all__ = [
    "MainFileOperation",
    "MainFileSelection",
    "standardize_name",
]
