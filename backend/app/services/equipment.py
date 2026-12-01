"""器材调度领域服务：从装备缺口筛选可领器材、出具领用凭单、推进器材交接。

业务边界：
- 只有“系统登记 + 整套 + 可用 + 未被占用”的器材才能被确认为投入；
- 备用部件和任何已撤出 / 维修中的器材都不进入可领结果，也不能被确认投入；
- 一套器材同一时间只能有一个交接人（一张有效领用凭单）；
- 领用凭单未办完就中断时，重试从原凭单继续，不重复开新单；
- 已办领用若因器材撤出受影响，凭单进入“待换器材”，出动前必须明确
  是否已经找到能代替的整机；
- 技术支撑确认投入时必须核对该器材的领用凭单，并把设备清单和经办人
  同步到对应队伍的出动记录。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

CLAIM_MODULE = "equipment_claim"
LEDGER_MODULE = "equipment_ledger"

LEDGER_FIELDS = [
    "器材名称", "器材编号", "用途", "器材构成", "可出动开始", "可出动结束",
    "登记方式", "核验状态", "存放地点", "管理员", "备注说明",
]

CLAIM_STATUS_OPEN = "待交接"
CLAIM_STATUS_DELIVERED = "已交付"
CLAIM_STATUS_CANCELLED = "已取消"
CLAIM_STATUS_TO_REPLACE = "待换器材"

ACTIVE_LEDGER_STATUSES = {"已领用", "已交付"}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _next_id(module: str) -> int:
    rows = store.rows(module)
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


class EquipmentService:
    MODULE = LEDGER_MODULE
    ENTITY = "器材"
    CLAIM_ENTITY = "器材领用凭单"

    # ---------- 台账读取 ----------

    def ledger(self) -> list[dict[str, Any]]:
        return store.rows(LEDGER_MODULE)

    def claims(self) -> list[dict[str, Any]]:
        return store.rows(CLAIM_MODULE)

    def find_ledger(self, ledger_id: int) -> dict[str, Any] | None:
        return store.find(LEDGER_MODULE, ledger_id)

    def find_claim(self, claim_id: int) -> dict[str, Any] | None:
        return store.find(CLAIM_MODULE, claim_id)

    # ---------- 可领器材筛选 ----------

    def search(
        self,
        *,
        purpose: str = "",
        window_start: str = "",
        window_end: str = "",
        keyword: str = "",
        quantity: int = 1,
    ) -> dict[str, Any]:
        """按出动时段和用途检索能投入的整套器材。

        返回：
        - items：满足全部可查证条件的系统登记整套器材；
        - excluded：被条件挡下的器材，逐条给出原因（已撤出 / 备用部件 / 被占用 …）；
        - unverified：只有文字备注、无法查证条件的手工登记台账，逐条说明哪些条件尚未查证。
        """
        purpose_text = purpose.strip()
        start = _parse_time(window_start)
        end = _parse_time(window_end)
        problems: list[str] = []
        if window_start and start is None:
            problems.append(f"出动开始时间「{window_start}」无法识别")
        if window_end and end is None:
            problems.append(f"出动结束时间「{window_end}」无法识别")
        if start and end and start > end:
            problems.append("出动开始时间晚于结束时间")
        if quantity < 1:
            problems.append("需要的器材数量至少为 1")

        conditions = {
            "用途": purpose_text or "未指定",
            "出动时段": f"{window_start or '不限'} 至 {window_end or '不限'}",
            "数量": quantity,
        }
        if problems:
            return {
                "ok": False,
                "message": "筛选条件有误：" + "；".join(problems),
                "conditions": conditions,
                "items": [], "excluded": [], "unverified": [], "total": 0,
            }

        matched: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        unverified: list[dict[str, Any]] = []

        for row in self.ledger():
            if keyword and keyword.casefold() not in str(row.get("器材名称", "")).casefold():
                continue
            if row.get("登记方式") != "系统登记":
                unverified.append({
                    "id": row.get("id"),
                    "器材名称": row.get("器材名称"),
                    "备注说明": row.get("备注说明", ""),
                    "未查证条件": self._unverified_conditions(row, purpose_text, start, end),
                    "原始记录": str(row.get("备注说明", "")),
                    "处理建议": "保留原手工台账不动；如需投入，先补齐登记并由管理员核验",
                })
                continue
            reason = self._blocking_reason(row, purpose_text, start, end)
            if reason:
                excluded.append({
                    "id": row.get("id"),
                    "器材名称": row.get("器材名称"),
                    "器材编号": row.get("器材编号", ""),
                    "status": row.get("status"),
                    "原因": reason,
                })
                continue
            matched.append(self._public_view(row))

        if quantity > 1 and len(matched) < quantity:
            return {
                "ok": False,
                "message": f"符合出动时段和用途的整套器材只有 {len(matched)} 套，不足 {quantity} 套",
                "conditions": conditions,
                "items": matched, "excluded": excluded, "unverified": unverified,
                "total": len(matched),
            }

        return {
            "ok": True,
            "message": (
                f"按出动时段和用途筛出 {len(matched)} 套可领器材"
                if matched else "没有符合出动时段和用途的整套器材"
            ),
            "conditions": conditions,
            "items": matched, "excluded": excluded, "unverified": unverified,
            "total": len(matched),
            "usageNote": "手工登记的台账只有文字备注，未参与条件判定；原始记录保持原样。",
        }

    def _blocking_reason(
        self,
        row: dict[str, Any],
        purpose: str,
        start: datetime | None,
        end: datetime | None,
    ) -> str | None:
        if row.get("登记方式") != "系统登记":
            return "手工登记台账，条件尚未查证"
        if row.get("器材构成") != "整套":
            return "只作备用部件，不能作为整套器材投入"
        if row.get("status") == "已撤出":
            return "已撤出，不能投入"
        if row.get("status") == "维修中":
            return "维修中，不能投入"
        # 已被有效领用占用的器材，不能再给第二队。
        claim_id = row.get("current_claim_id")
        if claim_id:
            claim = self.find_claim(int(claim_id))
            if claim and claim.get("status") in (
                CLAIM_STATUS_OPEN, CLAIM_STATUS_DELIVERED, CLAIM_STATUS_TO_REPLACE
            ):
                if claim.get("status") == CLAIM_STATUS_OPEN:
                    return (
                        f"已被领用凭单 {claim.get('凭单编号')} 占用（经办人 {claim.get('经办人')}），"
                        "交接未完成，只能由原交接人继续办理"
                    )
                if claim.get("status") == CLAIM_STATUS_TO_REPLACE:
                    return "原器材已撤出，正在办理换机，不能重复领用"
                return f"已交付给{claim.get('队伍名称') or '领用队伍'}，未归库"
        if row.get("status") == "已领用":
            return "已被领用，交接未完成"
        if row.get("status") == "已交付":
            return "已交付，未归库"
        if row.get("status") != "可用":
            return f"当前状态为{row.get('status')}，不能投入"
        if purpose and purpose.casefold() not in str(row.get("用途", "")).casefold():
            return f"用途为「{row.get('用途')}」，与所需用途不符"
        row_start = _parse_time(row.get("可出动开始"))
        row_end = _parse_time(row.get("可出动结束"))
        if start and (row_end is None or row_end < start):
            return "可出动时段在所需出动开始前已结束"
        if end and (row_start is None or row_start > end):
            return "可出动时段在所需出动结束后才开始"
        if start and row_start and row_start > start:
            return f"器材最早 {row.get('可出动开始')} 才能出动，晚于所需时段"
        if end and row_end and row_end < end:
            return f"器材最晚 {row.get('可出动结束')} 可动用，早于所需时段结束"
        return None

    def _unverified_conditions(
        self,
        row: dict[str, Any],
        purpose: str,
        start: datetime | None,
        end: datetime | None,
    ) -> list[str]:
        missing: list[str] = ["出动时段", "是否整套器材"]
        if purpose:
            missing.insert(0, "用途")
        if not str(row.get("器材编号") or "").strip():
            missing.append("器材编号")
        return missing

    def _public_view(self, row: dict[str, Any]) -> dict[str, Any]:
        view = {key: row.get(key) for key in ("id", "status", *LEDGER_FIELDS)}
        view["可供领用"] = self._blocking_reason(row, "", None, None) is None
        return view

    def list_ledger(self) -> dict[str, Any]:
        items = []
        for row in self.ledger():
            view = self._public_view(row)
            view["current_claim_id"] = row.get("current_claim_id")
            view["current_team_deploy_id"] = row.get("current_team_deploy_id")
            view["撤出原因"] = row.get("撤出原因")
            items.append(view)
        return {"items": items, "total": len(items)}

    def lookup_claims(self, values: dict[str, Any]) -> dict[str, Any]:
        """按器材编号、凭单号或调度单查领用办理情况。"""
        items = [dict(claim) for claim in self.claims()]
        if values.get("ledger_id") not in (None, ""):
            items = [c for c in items if c.get("ledger_id") == int(values["ledger_id"])]
        if values.get("claim_id") not in (None, ""):
            items = [c for c in items if c.get("id") == int(values["claim_id"])]
        if values.get("team_deploy_id") not in (None, ""):
            items = [c for c in items if c.get("team_deploy_id") == int(values["team_deploy_id"])]
        if values.get("器材编号"):
            items = [c for c in items if str(c.get("器材编号")) == str(values["器材编号"])]
        items.sort(key=lambda c: int(c.get("id", 0)), reverse=True)
        return {"items": items, "total": len(items)}

    def list_claims(self, team_deploy_id: int | None = None) -> dict[str, Any]:
        items = [dict(claim) for claim in self.claims()]
        if team_deploy_id is not None:
            items = [c for c in items if c.get("team_deploy_id") == team_deploy_id]
        items.sort(key=lambda c: int(c.get("id", 0)), reverse=True)
        return {"items": items, "total": len(items)}

    # ---------- 领用凭单 ----------

    def create_claim(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """选中一套器材后出具器材领用凭单。

        同一交接人 + 同一器材已有未办完的凭单时，直接返回原凭单继续办理。
        """
        ledger_id = values.get("ledger_id")
        try:
            ledger_id = int(ledger_id)
        except (TypeError, ValueError):
            return None, "必须选择一套器材才能出具领用凭单"
        ledger = self.find_ledger(ledger_id)
        if ledger is None:
            return None, "所选器材不存在或已归档"

        applicant = str(values.get("申请人") or values.get("经办人") or "").strip()
        handler = str(values.get("经办人") or values.get("申请人") or "").strip()
        if not handler:
            return None, "缺少必填字段：经办人"

        retry_of = values.get("resume_claim_id")
        if retry_of:
            existing = self.find_claim(int(retry_of))
            if existing is None:
                return None, f"要续办的领用凭单 {retry_of} 不存在"
            if existing.get("ledger_id") != ledger_id:
                return None, "续办凭单与所选器材不一致，请从原器材申请继续办理"
            if existing.get("经办人") != handler:
                return None, (
                    f"领用凭单 {existing.get('凭单编号')} 由 {existing.get('经办人')} 办理，"
                    "一套器材只能由原交接人继续这次交接"
                )
            if existing.get("status") == CLAIM_STATUS_OPEN:
                return existing, f"已恢复原领用凭单 {existing.get('凭单编号')}，可继续办理这次交接"
            if existing.get("status") == CLAIM_STATUS_TO_REPLACE:
                return None, f"原领用凭单 {existing.get('凭单编号')} 原器材已撤出，需先更换器材"
            if existing.get("status") == CLAIM_STATUS_CANCELLED:
                return None, f"原领用凭单 {existing.get('凭单编号')} 已取消，需重新出具凭单"

        team_deploy_id = values.get("team_deploy_id")
        if team_deploy_id in ("", None):
            team_deploy_id = None
        else:
            try:
                team_deploy_id = int(team_deploy_id)
            except (TypeError, ValueError):
                return None, "关联的调度单编号无法识别"

        # 中断后重试：同一交接人、同一器材仍有待交接凭单，继续原单。
        open_claim = self._open_claim_for(ledger_id, handler)
        if open_claim is not None:
            return open_claim, (
                f"领用凭单 {open_claim.get('凭单编号')} 仍在办理中，"
                "已按原器材申请继续这次交接"
            )

        reason = self._blocking_reason(ledger, "", None, None)
        if reason:
            return None, f"器材 {ledger.get('器材编号') or ledger.get('id')} 不能领用：{reason}"

        new_id = _next_id(CLAIM_MODULE)
        claim = {
            "id": new_id,
            "status": CLAIM_STATUS_OPEN,
            "pending": True,
            "abnormal": False,
            "凭单编号": f"LING-{datetime.now():%Y%m%d}-{new_id:04d}",
            "ledger_id": ledger_id,
            "器材名称": ledger.get("器材名称"),
            "器材编号": ledger.get("器材编号", ""),
            "用途": values.get("用途") or ledger.get("用途", ""),
            "出动开始": values.get("出动开始") or ledger.get("可出动开始", ""),
            "出动结束": values.get("出动结束") or ledger.get("可出动结束", ""),
            "出动时段": (
                f"{values.get('出动开始') or ledger.get('可出动开始', '')} 至 "
                f"{values.get('出动结束') or ledger.get('可出动结束', '')}"
            ),
            "队伍名称": values.get("队伍名称", ""),
            "team_deploy_id": team_deploy_id,
            "申请人": applicant,
            "经办人": handler,
            "交付时间": "",
            "交付设备清单": "",
            "是否已找到替代整机": False,
            "办理记录": [f"{_now()} 出具领用凭单，经办人 {handler}"],
        }
        self.claims().append(claim)
        ledger["current_claim_id"] = claim["id"]
        ledger["status"] = "已领用"
        ledger["pending"] = True
        ledger["current_team_deploy_id"] = team_deploy_id
        return claim, f"已出具器材领用凭单 {claim['凭单编号']}"

    def _open_claim_for(self, ledger_id: int, handler: str) -> dict[str, Any] | None:
        for claim in self.claims():
            if (
                claim.get("ledger_id") == ledger_id
                and claim.get("status") == CLAIM_STATUS_OPEN
                and claim.get("经办人") == handler
            ):
                return claim
        return None

    def claim_detail(self, claim_id: int) -> dict[str, Any] | None:
        claim = self.find_claim(claim_id)
        if claim is None:
            return None
        detail = dict(claim)
        ledger = self.find_ledger(int(claim.get("ledger_id", 0)))
        detail["器材"] = self._public_view(ledger) if ledger else None
        if claim.get("team_deploy_id"):
            detail["出动记录"] = store.find("team_deploy", int(claim["team_deploy_id"]))
        return detail

    def deliver_claim(self, claim_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """实际交付：核对凭单和器材后把设备清单、经办人同步到出动记录。"""
        claim = self.find_claim(claim_id)
        if claim is None:
            return None, "领用凭单不存在"
        if claim.get("status") == CLAIM_STATUS_DELIVERED:
            return claim, f"领用凭单 {claim.get('凭单编号')} 已交付，无需重复办理"
        if claim.get("status") == CLAIM_STATUS_TO_REPLACE:
            return None, (
                f"领用凭单 {claim.get('凭单编号')} 的原器材已撤出，"
                "请先找到能代替的整机并完成换机，再办理交付"
            )
        if claim.get("status") != CLAIM_STATUS_OPEN:
            return None, f"领用凭单 {claim.get('凭单编号')} 当前为{claim.get('status')}，不能交付"

        ledger = self.find_ledger(int(claim.get("ledger_id", 0)))
        if ledger is None:
            return None, "凭单对应的器材已不存在"
        if ledger.get("status") == "已撤出":
            return None, f"器材 {ledger.get('器材编号')} 已撤出，不能以已撤器材补足缺口"
        if ledger.get("status") == "维修中":
            return None, f"器材 {ledger.get('器材编号')} 维修中，不能交付"
        if ledger.get("status") != "已领用" or ledger.get("current_claim_id") != claim_id:
            return None, "器材已被其他凭单占用或状态已变化，不能交付"

        handler = str(values.get("经办人") or claim.get("经办人") or "").strip()
        if not handler:
            return None, "缺少必填字段：经办人"
        if handler != claim.get("经办人"):
            return None, f"经办人不一致：凭单由 {claim.get('经办人')} 办理"

        deploy = None
        if claim.get("team_deploy_id"):
            deploy = store.find("team_deploy", int(claim["team_deploy_id"]))
            if deploy is None:
                return None, "凭单关联的调度单不存在，无法同步出动记录"

        equipment_list = (
            str(values.get("交付设备清单") or "").strip()
            or f"{ledger.get('器材名称')}（{ledger.get('器材编号')}）整套：主机、电池组、充电器"
        )
        claim["status"] = CLAIM_STATUS_DELIVERED
        claim["pending"] = False
        claim["交付时间"] = _now()
        claim["交付设备清单"] = equipment_list
        claim["是否已找到替代整机"] = True
        claim.setdefault("办理记录", []).append(
            f"{claim['交付时间']} 确认交付，经办人 {handler}")

        ledger["status"] = "已交付"
        ledger["pending"] = False
        ledger["current_team_deploy_id"] = claim.get("team_deploy_id")

        if deploy is not None:
            self._sync_team_deploy(deploy, ledger, claim, equipment_list, handler)
        return claim, f"领用凭单 {claim.get('凭单编号')} 已交付，设备清单和经办人已同步到出动记录"

    def _sync_team_deploy(
        self,
        deploy: dict[str, Any],
        ledger: dict[str, Any],
        claim: dict[str, Any],
        equipment_list: str,
        handler: str,
    ) -> None:
        deploy["装备清单"] = equipment_list
        deploy["器材领用凭单"] = claim.get("凭单编号")
        deploy["领用经办人"] = handler
        deploy["领用器材"] = f"{ledger.get('器材名称')}（{ledger.get('器材编号')}）"
        deploy["器材可出动时段"] = f"{ledger.get('可出动开始')} 至 {ledger.get('可出动结束')}"
        deploy["器材异常"] = False
        deploy["待换器材"] = ""
        deploy["待换说明"] = ""
        records = deploy.setdefault("领用记录", [])
        records.append({
            "凭单编号": claim.get("凭单编号"),
            "领用器材": deploy["领用器材"],
            "设备清单": equipment_list,
            "经办人": handler,
            "交付时间": claim.get("交付时间"),
        })

    def replace_claim(self, claim_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """按原出动条件为受影响的领用凭单换一套可代替的整机。"""
        claim = self.find_claim(claim_id)
        if claim is None:
            return None, "领用凭单不存在"
        if claim.get("status") != CLAIM_STATUS_TO_REPLACE:
            return None, f"领用凭单当前为{claim.get('status')}，不需要更换器材"
        try:
            new_ledger_id = int(values.get("ledger_id"))
        except (TypeError, ValueError):
            return None, "必须选择一套可代替的整机"
        new_ledger = self.find_ledger(new_ledger_id)
        if new_ledger is None:
            return None, "所选器材不存在或已归档"
        purpose = str(claim.get("用途") or "")
        start = _parse_time(claim.get("出动开始"))
        end = _parse_time(claim.get("出动结束"))
        # 原器材仍挂着本凭单，先临时摘掉再判断新器材是否被占用。
        reason = self._blocking_reason(new_ledger, purpose, start, end)
        if reason:
            return None, (
                f"器材 {new_ledger.get('器材编号') or new_ledger.get('id')} "
                f"不满足原出动条件：{reason}"
            )

        old_ledger = self.find_ledger(int(claim.get("ledger_id", 0)))
        if old_ledger is not None and old_ledger.get("current_claim_id") == claim_id:
            old_ledger["current_claim_id"] = None
            if old_ledger.get("status") not in ("已撤出", "维修中"):
                old_ledger["status"] = "可用"
                old_ledger["pending"] = False

        new_ledger["current_claim_id"] = claim_id
        new_ledger["status"] = "已领用"
        new_ledger["pending"] = True
        new_ledger["current_team_deploy_id"] = claim.get("team_deploy_id")

        claim.setdefault("换机记录", []).append({
            "原器材": f"{claim.get('器材名称')}（{claim.get('器材编号')}）",
            "新器材": f"{new_ledger.get('器材名称')}（{new_ledger.get('器材编号')}）",
            "换机时间": _now(),
            "是否找到替代整机": True,
        })
        claim["ledger_id"] = new_ledger_id
        claim["器材名称"] = new_ledger.get("器材名称")
        claim["器材编号"] = new_ledger.get("器材编号", "")
        claim["status"] = CLAIM_STATUS_OPEN
        claim["pending"] = True
        claim["abnormal"] = False
        claim["器材已撤出"] = False
        claim["需换器材"] = False
        claim["是否已找到替代整机"] = True
        claim["交付时间"] = ""
        claim["交付设备清单"] = ""
        claim["待换说明"] = (
            f"已按原出动条件找到可代替的整机：{new_ledger.get('器材名称')}"
            f"（{new_ledger.get('器材编号')}），出动前已完成替换确认"
        )
        claim["替代整机确认时间"] = _now()
        claim.setdefault("办理记录", []).append(
            f"{_now()} 已找到替代整机 {new_ledger.get('器材名称')}"
            f"（{new_ledger.get('器材编号')}），领用凭单继续有效")
        if claim.get("team_deploy_id"):
            deploy = store.find("team_deploy", int(claim["team_deploy_id"]))
            if deploy is not None:
                deploy["器材异常"] = False
                deploy["待换器材"] = ""
                deploy["待换说明"] = claim["待换说明"]
                deploy["器材领用凭单"] = claim.get("凭单编号")
                deploy["领用经办人"] = claim.get("经办人")
        return claim, (
            f"已换为 {new_ledger.get('器材名称')}（{new_ledger.get('器材编号')}），"
            "原领用凭单继续办理"
        )

    def withdraw_ledger(
        self,
        ledger_id: int,
        reason: str,
        *,
        claim_id: int | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """技术班撤出器材；若已有领用凭单，凭单明确标为受影响的待换器材。"""
        ledger = self.find_ledger(ledger_id)
        if ledger is None:
            return None, "器材不存在"
        if ledger.get("status") == "已撤出":
            return ledger, f"器材 {ledger.get('器材编号')} 已在撤出状态"

        ledger["status"] = "已撤出"
        ledger["abnormal"] = True
        ledger["pending"] = False
        ledger["撤出原因"] = reason or "技术班确认异常，撤出处理"
        ledger["撤出时间"] = _now()

        affected = []
        for claim in self.claims():
            if claim.get("ledger_id") != ledger_id:
                continue
            if claim.get("status") not in (CLAIM_STATUS_OPEN, CLAIM_STATUS_DELIVERED):
                continue
            affected.append(claim)
            claim["abnormal"] = True
            claim["器材已撤出"] = True
            claim["撤出原因"] = ledger["撤出原因"]
            claim["是否已找到替代整机"] = False
            previous_status = claim.get("status")
            claim["status"] = CLAIM_STATUS_TO_REPLACE
            claim["pending"] = True
            claim["需换器材"] = True
            claim["受影响前状态"] = previous_status
            if previous_status == CLAIM_STATUS_OPEN:
                claim["待换说明"] = (
                    "原器材已撤出，出动前必须确认是否已找到能代替的整机；"
                    "找到后按原出动条件重新查询下一套器材。"
                )
            else:
                claim["待换说明"] = (
                    "已交付后器材被撤出，出动前必须补换整机并重新交付，"
                    "换机后设备清单和经办人会再次同步到出动记录。"
                )
            claim.setdefault("办理记录", []).append(
                f"{ledger['撤出时间']} 器材撤出：{ledger['撤出原因']}")
            if claim.get("team_deploy_id"):
                deploy = store.find("team_deploy", int(claim["team_deploy_id"]))
                if deploy is not None:
                    deploy["器材异常"] = True
                    deploy["待换器材"] = f"{ledger.get('器材名称')}（{ledger.get('器材编号')}）"
                    deploy["待换说明"] = claim.get("待换说明", "")
        return ledger, f"器材 {ledger.get('器材编号')} 已撤出，受影响凭单 {len(affected)} 张"

    def cancel_claim(self, claim_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        claim = self.find_claim(claim_id)
        if claim is None:
            return None, "领用凭单不存在"
        if claim.get("status") == CLAIM_STATUS_DELIVERED:
            return None, "已交付的凭单不能取消"
        if claim.get("status") == CLAIM_STATUS_CANCELLED:
            return claim, "领用凭单已取消"
        claim["status"] = CLAIM_STATUS_CANCELLED
        claim["pending"] = False
        claim["取消原因"] = str(values.get("原因") or values.get("remark") or "经办人取消")
        claim.setdefault("办理记录", []).append(
            f"{_now()} 取消领用：{claim['取消原因']}")
        ledger = self.find_ledger(int(claim.get("ledger_id", 0)))
        if ledger is not None and ledger.get("current_claim_id") == claim_id:
            ledger["current_claim_id"] = None
            if ledger.get("status") == "已领用":
                ledger["status"] = "可用"
                ledger["pending"] = False
        return claim, f"领用凭单 {claim.get('凭单编号')} 已取消"

    # ---------- 技术支撑确认投入 ----------

    def resolve_claim_for_support(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """给技术支撑记录找到要核对的领用凭单。

        优先用显式指定的 claim_id，其次用随记录带上的凭单号，最后按器材编号
        在已交付凭单里唯一匹配。
        """
        explicit = entry.get("claim_id") or entry.get("器材领用凭单")
        if explicit:
            try:
                claim = self.find_claim(int(explicit))
            except (TypeError, ValueError):
                claim = None
            if claim is not None:
                return claim
        equipment_no = str(entry.get("器材编号") or "").strip()
        if equipment_no:
            matches = [
                c for c in self.claims()
                if c.get("器材编号") == equipment_no
                and c.get("status") == CLAIM_STATUS_DELIVERED
            ]
            if len(matches) == 1:
                return matches[0]
        if entry.get("team_deploy_id"):
            matches = [
                c for c in self.claims()
                if c.get("team_deploy_id") == entry.get("team_deploy_id")
                and c.get("status") == CLAIM_STATUS_DELIVERED
            ]
            if len(matches) == 1:
                return matches[0]
        return None

    def confirm_tech_support(self, entry_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """技术支撑确认投入：必须核对器材领用凭单，不能以已撤器材补足缺口。"""
        entry = store.find("tech_support", entry_id)
        if entry is None:
            return None, f"支撑记录 {entry_id} 不存在或已归档"
        if entry.get("status") not in ("草稿", "待确认"):
            return None, f"支撑记录当前为{entry.get('status')}，不能再次确认投入"

        claim = None
        claim_value = values.get("claim_id") or entry.get("器材领用凭单")
        if claim_value not in (None, ""):
            try:
                claim = self.find_claim(int(claim_value))
            except (TypeError, ValueError):
                claim = None
        if claim is None:
            claim = self.resolve_claim_for_support(entry)
        if claim is None:
            return None, "确认投入前必须先核对器材领用凭单，当前未找到对应的已交付凭单"

        if claim.get("status") == CLAIM_STATUS_CANCELLED:
            return None, f"领用凭单 {claim.get('凭单编号')} 已取消，不能确认投入"
        if claim.get("status") == CLAIM_STATUS_TO_REPLACE:
            return None, (
                f"领用凭单 {claim.get('凭单编号')} 的原器材已撤出，"
                "尚未找到可代替的整机，不能确认投入"
            )
        if claim.get("status") == CLAIM_STATUS_OPEN:
            return None, (
                f"领用凭单 {claim.get('凭单编号')} 尚未交付，"
                "请先完成器材交接再确认投入"
            )
        if claim.get("status") != CLAIM_STATUS_DELIVERED:
            return None, f"领用凭单 {claim.get('凭单编号')} 当前为{claim.get('status')}，不能确认投入"

        ledger = self.find_ledger(int(claim.get("ledger_id", 0)))
        if ledger is None:
            return None, "领用凭单对应的器材不存在"
        if ledger.get("status") == "已撤出":
            return None, f"器材 {ledger.get('器材编号')} 已撤出，不能以已撤器材补足缺口"
        if ledger.get("status") != "已交付":
            return None, f"器材 {ledger.get('器材编号')} 当前为{ledger.get('status')}，不能确认投入"

        # 技术员不能给第二队开出同时有效的投入结果。
        for other in store.rows("tech_support"):
            if other.get("id") == entry_id:
                continue
            if other.get("status") not in ("待确认", "运行中"):
                continue
            if other.get("器材领用凭单") == claim.get("凭单编号"):
                return None, (
                    f"领用凭单 {claim.get('凭单编号')} 已被支撑记录 {other.get('id')} "
                    "用于投入，不能给第二队再开同时有效的投入结果"
                )
            if other.get("器材编号") == ledger.get("器材编号"):
                return None, (
                    f"器材 {ledger.get('器材编号')} 已被支撑记录 {other.get('id')} 投入，"
                    "不能给第二队再开同时有效的投入结果"
                )

        entry["status"] = "运行中"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["器材领用凭单"] = claim.get("凭单编号")
        entry["器材编号"] = ledger.get("器材编号")
        entry["投入设备"] = claim.get("交付设备清单") or entry.get("投入设备")
        entry["操作人员"] = claim.get("经办人") or entry.get("操作人员")
        entry["support_ticket_id"] = claim.get("id")

        if claim.get("team_deploy_id"):
            deploy = store.find("team_deploy", int(claim["team_deploy_id"]))
            if deploy is not None:
                self._sync_team_deploy(
                    deploy, ledger, claim,
                    claim.get("交付设备清单") or entry.get("投入设备", ""),
                    claim.get("经办人", ""),
                )
        return entry, f"支撑记录 {entry_id} 已确认投入，领用凭单 {claim.get('凭单编号')} 核对通过"

    def withdraw_claim(self, claim_id: int, reason: str) -> tuple[dict[str, Any] | None, str]:
        """技术班在申领过程中提交撤出：撤出该凭单对应的器材。"""
        claim = self.find_claim(claim_id)
        if claim is None:
            return None, "领用凭单不存在"
        ledger, message = self.withdraw_ledger(int(claim.get("ledger_id", 0)), reason)
        return ledger, message

    def withdraw_by_support(
        self, entry_id: int, reason: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """技术支撑执行撤出：撤出支撑记录关联的器材。

        可显式传 claim_id / ledger_id / 器材编号；都没有时按支撑记录上的器材编号找。
        """
        values = values or {}
        entry = store.find("tech_support", entry_id)
        if entry is None:
            return None, f"支撑记录 {entry_id} 不存在或已归档"
        ledger = None
        if values.get("claim_id") not in (None, ""):
            claim = self.find_claim(int(values["claim_id"]))
            if claim is not None:
                ledger = self.find_ledger(int(claim.get("ledger_id", 0)))
        if ledger is None and values.get("ledger_id") not in (None, ""):
            ledger = self.find_ledger(int(values["ledger_id"]))
        equipment_no = str(values.get("器材编号") or entry.get("器材编号") or "").strip()
        if ledger is None and equipment_no:
            for row in self.ledger():
                if str(row.get("器材编号") or "") == equipment_no:
                    ledger = row
                    break
        if ledger is None and entry.get("team_deploy_id"):
            for claim in self.claims():
                if (
                    claim.get("team_deploy_id") == entry.get("team_deploy_id")
                    and claim.get("status") in (CLAIM_STATUS_DELIVERED, CLAIM_STATUS_OPEN)
                ):
                    ledger = self.find_ledger(int(claim.get("ledger_id", 0)))
                    if ledger is not None:
                        break
        if ledger is None:
            return None, "支撑记录未关联可撤出的器材台账"
        ledger, message = self.withdraw_ledger(
            int(ledger["id"]), reason or f"技术班在支撑记录 {entry_id} 提交撤出")
        if ledger is None:
            return None, message
        entry["status"] = "已撤出"
        entry["pending"] = False
        entry["abnormal"] = True
        entry["撤出原因"] = ledger.get("撤出原因")
        return entry, message


equipment_service = EquipmentService()
