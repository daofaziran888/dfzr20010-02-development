"""颁奖批次领域服务：核发批次给颁奖台，并按批次核对可领取名单（颁奖视图）。

视图把三类证书呈现给颁奖台：当前批次队列、实物仍在本台的在办证书、
以及本批次已签收的联单。领奖资格只由已确认奖项和对应已确认选手产生。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.certificate import (
    batch_by_name,
    collectible_blocker,
    confirmed_award_for,
    custody_desk,
)
from app.store import store


class AwardBatchService(BaseModuleService):
    MODULE = "award_batch"
    ENTITY = "颁奖批次"
    OPERATION_TERM = "核发批次"
    ACTION_HOLD = None
    LIST_FIELDS = ["批次名称", "颁奖台", "证书类型", "核发日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["批次名称", "颁奖台"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"核发批次": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        batch_name = (values.get("批次名称") or "").strip()
        if batch_name and batch_by_name(batch_name) is not None:
            return f"颁奖批次「{batch_name}」已存在"
        return None

    def collection_view(self, batch_id: int) -> dict[str, Any] | None:
        """按颁奖批次核对的颁奖视图：哪些获奖者现在可以领证。"""
        batch = self.get_entry(batch_id)
        if batch is None:
            return None
        desk = (batch.get("颁奖台") or "").strip()
        batch_name = (batch.get("批次名称") or "").strip()

        items = []
        for cert in store.cross_read("certificate"):
            entry = self._view_item(cert, batch, desk, batch_name)
            if entry is not None:
                items.append(entry)

        collectible = sum(1 for item in items if item["可领取"])
        signed = sum(1 for item in items if item["签收状态"] == "已签收")
        return {
            "批次": batch,
            "颁奖台": desk,
            "名单": items,
            "汇总": {
                "记录数": len(items),
                "可领取": collectible,
                "已签收": signed,
                "待办理": len(items) - collectible - signed,
            },
        }

    def _view_item(
        self,
        cert: dict[str, Any],
        batch: dict[str, Any],
        desk: str,
        batch_name: str,
    ) -> dict[str, Any] | None:
        signed = cert.get("签收状态") == "已签收"
        if signed and (cert.get("签收批次") or "").strip() == batch_name:
            queue = "已签收联单"
        elif not signed and (cert.get("颁奖批次") or "").strip() == batch_name:
            queue = "当前批次"
        elif not signed and desk and custody_desk(cert, None) == desk:
            queue = "在办实物"
        else:
            return None

        blocker = None
        if not signed:
            cert_batch = batch if queue == "当前批次" else batch_by_name(
                cert.get("颁奖批次") or "")
            blocker = collectible_blocker(cert, cert_batch, desk)

        award = confirmed_award_for(cert.get("获得者") or "")
        return {
            "证书ID": cert.get("id"),
            "证书类型": cert.get("证书类型"),
            "获得者": cert.get("获得者"),
            "奖项名称": award.get("奖项名称") if award else None,
            "队列": queue,
            "可领取": blocker is None and not signed,
            "不可领取原因": blocker,
            "签收状态": "已签收" if signed else "未签收",
            "签收人": cert.get("签收人"),
            "证书编号": cert.get("证书编号"),
            "签收批次": cert.get("签收批次"),
            "签收台": cert.get("签收台"),
            "保管台": custody_desk(cert, batch_by_name(cert.get("颁奖批次") or "")),
            "颁奖批次": cert.get("颁奖批次"),
        }
