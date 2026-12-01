"""技术支撑领域服务：确认投入必须先核对器材领用凭单，撤出直接联动器材台账。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class TechSupportService(BaseModuleService):
    MODULE = "tech_support"
    ENTITY = "支撑记录"
    OPERATION_TERM = "确认投入"
    LIST_FIELDS = ["技术类型", "支撑事项", "投入设备", "操作人员", "支撑时段", "产出结果", "支撑状态", "备注说明"]
    REQUIRED_FIELDS = ["技术类型", "支撑事项", "投入设备"]
    STATUS_ORDER = ["草稿", "待确认", "运行中", "已撤出"]
    ACTION_RULES = {"确认投入": "运行中", "追加设备": "草稿", "执行撤出": "已撤出"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        from app.services.equipment import equipment_service

        if action == "确认投入":
            return equipment_service.confirm_tech_support(entry_id, {})
        if action == "执行撤出":
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            ledger, message = equipment_service.withdraw_by_support(entry_id, "", {})
            if ledger is not None:
                return entry, message
            # 未关联器材台账时按普通状态流转处理。
            return super().run_action(entry_id, action)
        return super().run_action(entry_id, action)
