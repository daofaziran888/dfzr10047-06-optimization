"""业务路由汇总：通用资源路由模块。

替换发布控制台需要以多个业务前缀挂载，因此在 main 中显式 include。
"""
from __future__ import annotations

from app.routers import resource

ROUTERS = [resource]
