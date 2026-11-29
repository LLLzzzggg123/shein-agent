"""通过 python -m audit_agent 启动程序。

Python 将执行交给 cli.main，再以它返回的状态码退出。
添加命令、修改参数或处理命令行错误时查看 cli.py。
"""

from .cli import main


raise SystemExit(main())
