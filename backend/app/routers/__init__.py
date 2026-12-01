"""业务路由汇总：通用资源路由 + 跨模块协同路由 + 器材调度路由。"""
from __future__ import annotations

from app.routers import cross_module, equipment, resource

ROUTERS = [resource, cross_module, equipment]
