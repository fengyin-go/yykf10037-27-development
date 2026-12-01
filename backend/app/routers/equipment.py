"""器材调度路由：可领器材筛选、领用凭单、器材交接和技术支撑撤出。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import ActionResult, EntryPayload
from app.services.equipment import equipment_service
from app.services.team_deploy import TeamDeployService
from app.store import store

router = APIRouter(prefix="/api/equipment", tags=["器材调度"])

TEAM_DEPLOY = TeamDeployService()


def _claim_or_404(claim_id: int) -> dict[str, Any]:
    claim = equipment_service.find_claim(claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail=f"器材领用凭单 {claim_id} 不存在")
    return claim


@router.get("/ledger")
def read_ledger() -> dict[str, Any]:
    """读取器材台账（含手工登记的历史装备清单，原文不动）。"""
    return equipment_service.list_ledger()


@router.post("/search")
def search_available(payload: EntryPayload) -> dict[str, Any]:
    """按出动时段和用途检索能投入的整套器材。"""
    values = payload.values
    try:
        quantity = int(values.get("数量") or values.get("quantity") or 1)
    except (TypeError, ValueError):
        quantity = -1
    return equipment_service.search(
        purpose=str(values.get("用途") or values.get("purpose") or ""),
        window_start=str(values.get("出动开始") or values.get("window_start") or ""),
        window_end=str(values.get("出动结束") or values.get("window_end") or ""),
        keyword=str(values.get("器材名称") or values.get("keyword") or ""),
        quantity=quantity,
    )


@router.get("/claims")
def list_claims(team_deploy_id: int | None = Query(default=None)) -> dict[str, Any]:
    """领用凭单列表；可按调度单筛选，用于刷新后确认这笔领用仍由谁办理。"""
    return equipment_service.list_claims(team_deploy_id)


@router.post("/claims/lookup")
def lookup_claims(payload: EntryPayload) -> dict[str, Any]:
    """按器材、凭单或调度单查询领用办理情况（刷新后仍能看到由谁办理）。"""
    return equipment_service.lookup_claims(payload.values)


@router.post("/claims", response_model=ActionResult)
def create_claim(payload: EntryPayload) -> ActionResult:
    """选中一套器材后出具器材领用凭单（重试时从原凭单继续）。"""
    claim, message = equipment_service.create_claim(payload.values)
    return ActionResult(ok=claim is not None, message=message, entry=claim)


@router.get("/claims/{claim_id}")
def get_claim(claim_id: int) -> dict[str, Any]:
    claim = equipment_service.claim_detail(claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail=f"器材领用凭单 {claim_id} 不存在")
    return claim


@router.post("/claims/{claim_id}/deliver", response_model=ActionResult)
def deliver_claim(claim_id: int, payload: EntryPayload) -> ActionResult:
    """实际交付：核对凭单后把设备清单、经办人同步到出动记录。"""
    claim, message = equipment_service.deliver_claim(claim_id, payload.values)
    return ActionResult(ok=claim is not None, message=message, entry=claim)


@router.post("/claims/{claim_id}/replace", response_model=ActionResult)
def replace_claim(claim_id: int, payload: EntryPayload) -> ActionResult:
    """原器材被撤出后，按原出动条件换一套可代替的整机。"""
    claim, message = equipment_service.replace_claim(claim_id, payload.values)
    return ActionResult(ok=claim is not None, message=message, entry=claim)


@router.post("/claims/{claim_id}/cancel", response_model=ActionResult)
def cancel_claim(claim_id: int, payload: EntryPayload) -> ActionResult:
    claim, message = equipment_service.cancel_claim(claim_id, payload.values)
    return ActionResult(ok=claim is not None, message=message, entry=claim)


@router.post("/claims/{claim_id}/withdraw", response_model=ActionResult)
def withdraw_claim(claim_id: int, payload: EntryPayload) -> ActionResult:
    """技术班在申领过程中提交撤出：撤出该凭单对应的器材。"""
    ledger, message = equipment_service.withdraw_claim(
        claim_id, str(payload.values.get("撤出原因") or payload.remark or ""))
    return ActionResult(ok=ledger is not None, message=message, entry=ledger)


@router.post("/ledger/{ledger_id}/withdraw", response_model=ActionResult)
def withdraw_ledger(ledger_id: int, payload: EntryPayload) -> ActionResult:
    """技术班提交撤出；已有领用凭单会标记为受影响的待换器材。"""
    ledger, message = equipment_service.withdraw_ledger(
        ledger_id, str(payload.values.get("撤出原因") or payload.remark or ""))
    return ActionResult(ok=ledger is not None, message=message, entry=ledger)


@router.post("/tech-support/{entry_id}/confirm", response_model=ActionResult)
def confirm_tech_support(entry_id: int, payload: EntryPayload) -> ActionResult:
    """技术支撑确认投入：核对器材领用凭单并同步出动记录。"""
    entry, message = equipment_service.confirm_tech_support(entry_id, payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/tech-support/{entry_id}/withdraw", response_model=ActionResult)
def withdraw_by_support(entry_id: int, payload: EntryPayload) -> ActionResult:
    """技术支撑执行撤出：撤出该支撑记录投入的器材，并影响其领用凭单。"""
    entry, message = equipment_service.withdraw_by_support(
        entry_id, str(payload.values.get("撤出原因") or payload.remark or ""),
        payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/claims-by-deploy/{deploy_id}")
def claims_by_deploy(deploy_id: int) -> dict[str, Any]:
    """按调度单查询领用办理情况（刷新后仍能看到经办人）。"""
    deploy = store.find("team_deploy", deploy_id)
    if deploy is None:
        raise HTTPException(status_code=404, detail=f"调度单 {deploy_id} 不存在")
    claims = equipment_service.list_claims(deploy_id)["items"]
    return {"调度单": deploy, "领用凭单": claims, "total": len(claims)}


@router.get("/deploy/{deploy_id}/gap")
def read_deploy_gap(deploy_id: int) -> dict[str, Any]:
    """从队伍调度单的装备缺口出发，按出动时段和用途检索可领器材。"""
    result, message = TEAM_DEPLOY.equipment_gap(deploy_id)
    if result is None:
        raise HTTPException(status_code=404, detail=message)
    return result
