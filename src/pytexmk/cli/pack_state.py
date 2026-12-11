"""投稿包编排与展示层共享的稳定上下文。"""

from dataclasses import dataclass
from pathlib import Path

from .state import WorkflowState


@dataclass
class SubmissionContext:
    """一次 ``-sp`` 调用的稳定上下文，避免各阶段重复解包状态。"""

    args: object
    state: WorkflowState
    root: Path
    submit_dir: str
    sanitize: bool
    verbose: bool
    quiet: bool
    started: float
    elapsed: float = 0.0
