"""Streamlit 一键启动入口：``streamlit run app.py``。

若脚本所在目录下存在 ``src/bess_arbitrage``，优先将其加入 ``sys.path`` 首位，确保从仓库启动时
运行的就是当前仓库代码（即使用户尚未执行 ``pip install -e .``，或系统里另装过其他版本）。
若不存在本地源码（例如作为已安装包入口调用），再回退导入已安装的 ``bess_arbitrage``。
"""

from __future__ import annotations

import sys
from pathlib import Path

_LOCAL_SRC = Path(__file__).resolve().parent / "src"
if (_LOCAL_SRC / "bess_arbitrage").is_dir():
    _src_str = str(_LOCAL_SRC)
    if _src_str in sys.path:
        sys.path.remove(_src_str)
    sys.path.insert(0, _src_str)


def _load_main():
    """返回 ``bess_arbitrage.webapp.main`` 入口函数。"""
    from bess_arbitrage.webapp import main

    return main


if __name__ == "__main__":
    _load_main()()
