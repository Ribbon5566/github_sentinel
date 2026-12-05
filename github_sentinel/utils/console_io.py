from __future__ import annotations

import sys

from rich.console import Console
from rich.markdown import Markdown

console = Console()

# 旧版 Windows 控制台常为 GBK/CP936，rich 渲染 Markdown 会生成 “•” 等无法编码的符号
_PROBE = "•—…"


def supports_unicode() -> bool:
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        _PROBE.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def print_markdown(content: str) -> None:
    if supports_unicode():
        console.print(Markdown(content))
    else:
        console.print(content, markup=False, highlight=False)
