"""器材调度：可领筛选、领用凭单、撤出换机、技术支撑确认投入。"""
from __future__ import annotations

import unittest

from app.services.equipment import equipment_service
from app.store import Store, store


def fresh_store() -> None:
    """每个用例重置内存台账，避免用例之间互相污染。"""
    rebuilt = Store()
    store._tables = rebuilt._tables


class TestSearchAvailable(unittest.TestCase):
    def setUp(self) -> None:
        fresh_store()

    def test_filters_by_window_and_purpose(self):
        result = equipment_service.search(
            purpose="应急供电", window_start="2026-08-16 08:00",
            window_end="2026-08-17 20:00")
        self.assertTrue(result["ok"])
        ids = {item["id"] for item in result["items"]}
        self.assertIn(1, ids)
        self.assertIn(2, ids)

    def test_excludes_withdrawn_and_spare_part(self):
        result = equipment_service.search(purpose="应急供电")
        excluded = {item["id"]: item["原因"] for item in result["excluded"]}
        self.assertIn("已撤出", excluded[3])
        self.assertIn("备用部件", excluded[4])
        self.assertNotIn(3, {item["id"] for item in result["items"]})
        self.assertNotIn(4, {item["id"] for item in result["items"]})

    def test_manual_ledger_is_unverified_and_untouched(self):
        before = [dict(row) for row in store.rows("equipment_ledger") if row["登记方式"] == "手工登记"]
        result = equipment_service.search(purpose="应急供电", window_start="2026-08-16 08:00")
        unverified = {item["id"]: item for item in result["unverified"]}
        self.assertIn(6, unverified)
        self.assertIn("用途", unverified[6]["未查证条件"])
        self.assertIn("出动时段", unverified[6]["未查证条件"])
        self.assertIn("是否整套器材", unverified[6]["未查证条件"])
        after = [dict(row) for row in store.rows("equipment_ledger") if row["登记方式"] == "手工登记"]
        self.assertEqual(before, after)

    def test_window_outside_availability_is_excluded(self):
        result = equipment_service.search(purpose="应急供电", window_start="2026-09-01 08:00")
        self.assertEqual(result["items"], [])


class TestClaimLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        fresh_store()

    def test_one_handler_per_equipment(self):
        claim, _ = equipment_service.create_claim({"ledger_id": 1, "经办人": "王调度"})
        self.assertIsNotNone(claim)
        again, message = equipment_service.create_claim({"ledger_id": 1, "经办人": "李调度"})
        self.assertIsNone(again)
        self.assertIn("占用", message)

    def test_retry_resumes_original_claim(self):
        first, _ = equipment_service.create_claim({"ledger_id": 1, "经办人": "王调度"})
        retried, message = equipment_service.create_claim({"ledger_id": 1, "经办人": "王调度"})
        self.assertEqual(first["id"], retried["id"])
        self.assertIn("继续", message)
        self.assertEqual(len(equipment_service.claims()), 1)

    def test_deliver_syncs_team_deploy(self):
        claim, _ = equipment_service.create_claim({
            "ledger_id": 1, "经办人": "王调度", "队伍名称": "厦门市蓝天救援队",
            "team_deploy_id": 2,
        })
        delivered, message = equipment_service.deliver_claim(
            claim["id"], {"经办人": "王调度",
                          "交付设备清单": "便携电源（EQ-PWR-001）整套：主机、电池组、充电器"})
        self.assertIsNotNone(delivered)
        self.assertIn("同步", message)
        deploy = store.find("team_deploy", 2)
        self.assertEqual(deploy["器材领用凭单"], claim["凭单编号"])
        self.assertEqual(deploy["领用经办人"], "王调度")
        self.assertIn("EQ-PWR-001", deploy["装备清单"])
        # 刷新后仍能按调度单查到这笔领用由谁办理
        listed = equipment_service.list_claims(2)["items"]
        self.assertEqual(listed[0]["经办人"], "王调度")

    def test_withdraw_before_delivery_marks_to_replace(self):
        claim, _ = equipment_service.create_claim({
            "ledger_id": 1, "经办人": "王调度", "team_deploy_id": 2,
            "用途": "应急供电", "出动开始": "2026-08-16 08:00", "出动结束": "2026-08-17 20:00",
        })
        ledger, message = equipment_service.withdraw_ledger(1, "电池异常")
        self.assertIn("撤出", message)
        self.assertEqual(equipment_service.find_claim(claim["id"])["status"], "待换器材")
        blocked, block_message = equipment_service.deliver_claim(claim["id"], {"经办人": "王调度"})
        self.assertIsNone(blocked)
        self.assertIn("撤出", block_message)
        deploy = store.find("team_deploy", 2)
        self.assertTrue(deploy["器材异常"])

    def test_replace_with_next_available_unit(self):
        claim, _ = equipment_service.create_claim({
            "ledger_id": 1, "经办人": "王调度", "team_deploy_id": 2,
            "用途": "应急供电", "出动开始": "2026-08-16 08:00", "出动结束": "2026-08-17 20:00",
        })
        equipment_service.withdraw_ledger(1, "电池异常")
        # 按原出动条件查到下一套
        search = equipment_service.search(
            purpose="应急供电", window_start="2026-08-16 08:00",
            window_end="2026-08-17 20:00")
        self.assertTrue(search["ok"])
        next_id = search["items"][0]["id"]
        replaced, message = equipment_service.replace_claim(claim["id"], {"ledger_id": next_id})
        self.assertIsNotNone(replaced, message)
        self.assertEqual(equipment_service.find_claim(claim["id"])["status"], "待交接")
        self.assertTrue(equipment_service.find_claim(claim["id"])["是否已找到替代整机"])

    def test_withdraw_during_application_then_replace_and_deliver(self):
        """撤出在申领过程中到达：待换器材 → 换下一套整机 → 到手清单同步。"""
        claim, _ = equipment_service.create_claim({
            "ledger_id": 1, "经办人": "王调度", "队伍名称": "厦门市蓝天救援队",
            "team_deploy_id": 2, "用途": "应急供电",
            "出动开始": "2026-08-16 08:00", "出动结束": "2026-08-17 20:00",
        })
        # 技术班在申领过程中提交撤出
        ledger, message = equipment_service.withdraw_claim(claim["id"], "电池异常")
        self.assertIsNotNone(ledger, message)
        self.assertEqual(equipment_service.find_claim(claim["id"])["status"], "待换器材")
        # 原领用凭单不能直接续办，也不能交付
        resumed, resume_message = equipment_service.create_claim({
            "ledger_id": 1, "经办人": "王调度", "resume_claim_id": claim["id"],
        })
        self.assertIsNone(resumed)
        self.assertIn("撤出", resume_message)
        # 按原出动条件查询下一套
        search = equipment_service.search(
            purpose="应急供电", window_start="2026-08-16 08:00",
            window_end="2026-08-17 20:00")
        self.assertTrue(search["ok"])
        self.assertEqual([item["id"] for item in search["items"]], [2])
        replaced, replace_message = equipment_service.replace_claim(
            claim["id"], {"ledger_id": 2})
        self.assertIsNotNone(replaced, replace_message)
        delivered, deliver_message = equipment_service.deliver_claim(
            claim["id"], {"经办人": "王调度",
                          "交付设备清单": "便携电源（EQ-PWR-002）整套：主机、电池组、充电器"})
        self.assertIsNotNone(delivered, deliver_message)
        deploy = store.find("team_deploy", 2)
        self.assertIn("EQ-PWR-002", deploy["装备清单"])
        self.assertEqual(deploy["领用经办人"], "王调度")
        listed = equipment_service.list_claims(2)["items"]
        self.assertEqual(listed[0]["经办人"], "王调度")

    def test_withdraw_after_delivery_requires_new_unit(self):
        claim, _ = equipment_service.create_claim({
            "ledger_id": 1, "经办人": "王调度", "team_deploy_id": 2,
            "用途": "应急供电", "出动开始": "2026-08-16 08:00", "出动结束": "2026-08-17 20:00",
        })
        equipment_service.deliver_claim(claim["id"], {"经办人": "王调度"})
        equipment_service.withdraw_ledger(1, "电池异常")
        self.assertEqual(equipment_service.find_claim(claim["id"])["status"], "待换器材")
        # 已撤器材不能补足缺口
        entry, message = equipment_service.confirm_tech_support(2, {"claim_id": claim["id"]})
        self.assertIsNone(entry)
        self.assertIn("撤出", message)

    def test_cannot_deliver_withdrawn_equipment(self):
        claim, _ = equipment_service.create_claim({"ledger_id": 1, "经办人": "王调度"})
        equipment_service.withdraw_ledger(1, "电池异常")
        # 已撤器材不能交付
        delivered, message = equipment_service.deliver_claim(claim["id"], {"经办人": "王调度"})
        self.assertIsNone(delivered)
        self.assertIn("撤出", message)


class TestTechSupportConfirm(unittest.TestCase):
    def setUp(self) -> None:
        fresh_store()

    def _delivered_claim(self) -> dict:
        claim, _ = equipment_service.create_claim({
            "ledger_id": 1, "经办人": "王调度", "队伍名称": "厦门市蓝天救援队",
            "team_deploy_id": 2,
        })
        equipment_service.deliver_claim(claim["id"], {"经办人": "王调度"})
        return equipment_service.find_claim(claim["id"])

    def test_confirm_requires_claim(self):
        entry, message = equipment_service.confirm_tech_support(3, {})
        self.assertIsNone(entry)
        self.assertIn("领用凭单", message)

    def test_confirm_checks_claim_and_syncs(self):
        claim = self._delivered_claim()
        entry, message = equipment_service.confirm_tech_support(2, {"claim_id": claim["id"]})
        self.assertIsNotNone(entry, message)
        self.assertEqual(entry["status"], "运行中")
        self.assertEqual(entry["器材领用凭单"], claim["凭单编号"])
        deploy = store.find("team_deploy", 2)
        self.assertEqual(deploy["领用经办人"], "王调度")
        self.assertIn("便携电源", deploy["装备清单"])

    def test_cannot_open_second_effective_support_for_another_team(self):
        claim = self._delivered_claim()
        first, _ = equipment_service.confirm_tech_support(2, {"claim_id": claim["id"]})
        self.assertIsNotNone(first)
        second_entry = {
            "id": 99, "status": "待确认", "pending": True, "abnormal": False,
            "技术类型": "现场供电", "支撑事项": "第二队照明",
            "投入设备": "便携电源", "器材编号": "EQ-PWR-001",
            "操作人员": "李技术员", "支撑时段": "2026-08-16 09:00",
            "产出结果": "待产出", "支撑状态": "待确认", "备注说明": "",
        }
        store.rows("tech_support").append(second_entry)
        entry, message = equipment_service.confirm_tech_support(99, {"claim_id": claim["id"]})
        self.assertIsNone(entry)
        self.assertIn("第二队", message)

    def test_withdrawn_equipment_cannot_be_confirmed(self):
        claim = self._delivered_claim()
        equipment_service.withdraw_ledger(1, "电池异常")
        entry, message = equipment_service.confirm_tech_support(2, {"claim_id": claim["id"]})
        self.assertIsNone(entry)
        self.assertIn("撤出", message)


if __name__ == "__main__":
    unittest.main()
