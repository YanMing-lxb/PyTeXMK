"""配置层：内置默认值与加载合并（loader）、校验（schema）、rc 文本层（rc）。"""

from pytexmk.config.loader import DEFAULT_CONFIG, ConfigParser
from pytexmk.config.rc import load_existing_entries
from pytexmk.config.schema import config_errors

__all__ = [
    "DEFAULT_CONFIG",
    "ConfigParser",
    "config_errors",
    "load_existing_entries",
]
