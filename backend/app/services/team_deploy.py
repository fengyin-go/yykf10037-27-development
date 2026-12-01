"""队伍调度领域服务：状态流转外，装备缺口按器材台账筛选领用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class TeamDeployService(BaseModuleService):
    MODULE = "team_deploy"
    ENTITY = "调度单"
    OPERATION_TERM = "确认出动"
    LIST_FIELDS = ["队伍名称", "出动人数", "装备清单", "出动时间", "目标区域", "负责人", "调度状态", "备注说明"]
    REQUIRED_FIELDS = ["队伍名称", "出动人数", "装备清单"]
    STATUS_ORDER = ["草稿", "待确认", "已出动", "已归建"]
    ACTION_RULES = {"确认出动": "已出动", "调整部署": "草稿", "执行归建": "已归建"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is not None and action == "确认出动" and entry.get("器材异常"):
            return None, (
                f"调度单 {entry_id} 的领用器材已撤出或异常，"
                f"出动前必须确认是否已找到能代替的整机（待换：{entry.get('待换器材', '')}）"
            )
        return super().run_action(entry_id, action)

    def equipment_gap(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """从调度单定位装备缺口：按出动时段和用途检索可领器材。"""
        from app.services.equipment import equipment_service

        deploy = self.get_entry(entry_id)
        if deploy is None:
            return None, f"调度单 {entry_id} 不存在或已归档"
        purpose = str(deploy.get("装备用途") or deploy.get("装备清单") or "")
        result = equipment_service.search(
            purpose=purpose,
            window_start=str(deploy.get("出动时间") or ""),
            window_end=str(deploy.get("出动结束时间") or deploy.get("出动时间") or ""),
            keyword=str(deploy.get("器材名称") or "便携电源"),
        )
        result["调度单"] = deploy
        return result, result.get("message", "")
