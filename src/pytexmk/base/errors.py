"""纯错误类型与退出码：不依赖终端、Rich 或 CLI 展示。"""

# 退出码约定（遵循 Unix 惯例：0=成功，非 0=错误）
EXIT_OK = 0                          # 成功完成（默认）
EXIT_ERROR = 1                       # 一般性错误：参数/路径/主文件等
EXIT_PROJECT_NOT_FOUND = 3           # -s 子项目别名未命中
EXIT_CONFIG_ERROR = 4                # 配置文件解析失败
EXIT_COMPILE_FAILED = 5              # LaTeX/Bib/Index 子进程编译失败
EXIT_REPORT_FAILED = 9               # -r 报告导出失败


class PyTeXMKError(Exception):
    """携带退出码的业务异常：core 层报错，CLI 边界统一收口。

    只用 ``code`` 表达"进程应以什么码退出"，``message`` 为空表示调用方
    已经把可读原因打印过了（logger.error / console.print），边界层不得重复
    输出；非空时由边界层按 ``logger.error(message)`` 原样打印，保证与旧实现
    "先打日志再 exit" 的终端输出逐行一致。
    """

    def __init__(self, code: int, message: str = "") -> None:
        super().__init__(message or f"PyTeXMK error {code}")
        self.code = int(code)
        self.message = message
