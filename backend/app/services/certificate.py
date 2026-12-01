"""证书印制领域服务：确认印制后提供独立的领证签收动作，支持批次调整与实物交接。

领奖资格只由「已确认奖项 + 对应已确认选手」产生；签收联单落下当时的
颁奖批次、签收台和签收人，之后改批也不改写。同一张证书在新旧队列同时
可见时，签收状态只翻转一次，重复核销会被拒绝。实物保管台与所属批次分离：
纸件未交接前，新批次所属颁奖台不能仅凭批次上的记录核销该证。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def batch_by_name(batch_name: str) -> dict[str, Any] | None:
    """按批次名称查找颁奖批次。"""
    name = (batch_name or "").strip()
    if not name:
        return None
    return next(
        (b for b in store.cross_read("award_batch")
         if (b.get("批次名称") or "").strip() == name),
        None,
    )


def confirmed_award_for(winner: str) -> dict[str, Any] | None:
    """查找颁发对象为该获奖者的已确认奖项。"""
    name = (winner or "").strip()
    if not name:
        return None
    return next(
        (a for a in store.cross_read("award")
         if (a.get("颁发对象") or "").strip() == name
         and a.get("status") == "已确认"),
        None,
    )


def confirmed_athlete_for(winner: str) -> dict[str, Any] | None:
    """查找该获奖者对应的已确认选手。"""
    name = (winner or "").strip()
    if not name:
        return None
    return next(
        (a for a in store.cross_read("athlete")
         if (a.get("姓名") or "").strip() == name
         and a.get("status") == "已确认"),
        None,
    )


def custody_desk(cert: dict[str, Any], batch: dict[str, Any] | None) -> str:
    """证书实物当前保管台：显式保管台优先，缺省回落到所属批次的颁奖台。"""
    desk = (cert.get("保管台") or "").strip()
    if desk:
        return desk
    if batch:
        return (batch.get("颁奖台") or "").strip()
    return ""


def collectible_blocker(
    cert: dict[str, Any],
    batch: dict[str, Any] | None,
    desk: str | None = None,
) -> str | None:
    """对照核发批次的可领取记录做核对，返回不可领取原因；None 表示可领取。"""
    if batch is None:
        return "证书未登记到颁奖批次"
    if batch.get("status") != "已确认":
        return f"颁奖批次「{batch.get('批次名称', '')}」尚未核发"
    if cert.get("status") != "已确认":
        return "证书未完成确认印制"
    if cert.get("签收状态") == "已签收":
        return "证书已签收"
    winner = (cert.get("获得者") or "").strip()
    if confirmed_award_for(winner) is None:
        return f"获得者「{winner}」没有已确认奖项，无领奖资格"
    if confirmed_athlete_for(winner) is None:
        return f"获得者「{winner}」不是已确认选手，无领奖资格"
    if desk is not None:
        holder = custody_desk(cert, batch)
        if holder and desk.strip() != holder:
            return f"证书实物仍由「{holder}」保管，未交接前「{desk.strip()}」不能核销"
    return None


class CertificateService(BaseModuleService):
    MODULE = "certificate"
    ENTITY = "证书"
    OPERATION_TERM = "确认印制"
    ACTION_HOLD = None
    LIST_FIELDS = ["证书类型", "获得者", "印制数量", "发放日期", "颁奖批次", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["证书类型", "获得者", "印制数量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认印制": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        batch_name = (values.get("颁奖批次") or "").strip()
        if batch_name and batch_by_name(batch_name) is None:
            return f"颁奖批次「{batch_name}」不存在"
        return None

    def _cross_create_post(self, entry: dict[str, Any], values: dict[str, Any]) -> None:
        """登记发放：证书进入批次时，实物默认由该批次颁奖台保管。"""
        batch = batch_by_name(entry.get("颁奖批次") or "")
        if batch is not None and not (entry.get("保管台") or "").strip():
            entry["保管台"] = (batch.get("颁奖台") or "").strip()

    def _run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "领证签收":
            return self._sign_collection(entry_id, values or {})
        if action == "调整批次":
            return self._rebatch(entry_id, values or {})
        if action == "交接实物":
            return self._handover(entry_id, values or {})
        return super()._run_action(entry_id, action, values)

    def _sign_collection(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """领证签收：对照核发批次可领取记录，落下签收人和证书编号，取消再领资格。"""
        cert = store.find(self.MODULE, entry_id)
        if cert is None:
            return None, f"证书 {entry_id} 不存在或已归档"
        if cert.get("签收状态") == "已签收":
            return None, (
                f"证书 {entry_id} 已由「{cert.get('签收人', '')}」签收"
                f"（证书编号 {cert.get('证书编号', '')}），不能重复核销"
            )
        batch = batch_by_name(cert.get("颁奖批次") or "")
        desk = (values.get("颁奖台") or "").strip() or custody_desk(cert, batch)
        blocker = collectible_blocker(cert, batch, desk)
        if blocker:
            return None, blocker

        signer = (values.get("签收人") or "").strip()
        if not signer:
            return None, "缺少签收人，无法办理领证签收"
        serial = (values.get("证书编号") or "").strip()
        if not serial:
            return None, "缺少证书编号，无法办理领证签收"
        used = next(
            (c for c in store.rows(self.MODULE)
             if c.get("id") != entry_id
             and c.get("签收状态") == "已签收"
             and (c.get("证书编号") or "").strip() == serial),
            None,
        )
        if used is not None:
            return None, f"证书编号「{serial}」已被证书 {used['id']} 使用"

        cert["签收状态"] = "已签收"
        cert["签收人"] = signer
        cert["证书编号"] = serial
        cert["签收批次"] = (cert.get("颁奖批次") or "").strip()
        cert["签收台"] = custody_desk(cert, batch)
        cert["签收时间"] = datetime.now().isoformat(timespec="seconds")
        cert["pending"] = False
        return cert, f"证书已领证签收：签收人{signer}，证书编号{serial}"

    def _rebatch(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """调整批次：只改所属批次，实物保管台不动，未办完的签收可接续。"""
        cert = store.find(self.MODULE, entry_id)
        if cert is None:
            return None, f"证书 {entry_id} 不存在或已归档"
        if cert.get("签收状态") == "已签收":
            return None, (
                f"证书 {entry_id} 已签收，联单保留批次「{cert.get('签收批次', '')}」"
                f"和签收人「{cert.get('签收人', '')}」，不能调整批次"
            )
        new_batch_name = (values.get("颁奖批次") or values.get("批次") or "").strip()
        if not new_batch_name:
            return None, "缺少目标批次，无法调整"
        if new_batch_name == (cert.get("颁奖批次") or "").strip():
            return None, f"证书已登记在批次「{new_batch_name}」"
        batch = batch_by_name(new_batch_name)
        if batch is None:
            return None, f"颁奖批次「{new_batch_name}」不存在"
        if batch.get("status") != "已确认":
            return None, f"颁奖批次「{new_batch_name}」尚未核发，不能受理改批"

        old_batch_name = (cert.get("颁奖批次") or "").strip()
        holder = custody_desk(cert, batch_by_name(old_batch_name))
        cert["颁奖批次"] = new_batch_name
        return cert, (
            f"证书已由批次「{old_batch_name or '未登记批次'}」调整至「{new_batch_name}」，"
            f"实物仍由「{holder or '未定'}」保管"
        )

    def _handover(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """交接实物：把证书纸件移交给当前所属批次的颁奖台。"""
        cert = store.find(self.MODULE, entry_id)
        if cert is None:
            return None, f"证书 {entry_id} 不存在或已归档"
        if cert.get("签收状态") == "已签收":
            return None, f"证书 {entry_id} 已签收，实物已交付领取人，无需交接"
        batch = batch_by_name(cert.get("颁奖批次") or "")
        if batch is None:
            return None, "证书未登记到颁奖批次，无法确定交接对象"
        desk = (batch.get("颁奖台") or "").strip()
        holder = custody_desk(cert, batch)
        if holder == desk:
            return None, f"证书实物已在「{desk}」，无需交接"
        cert["保管台"] = desk
        return cert, f"证书实物已由「{holder}」交接至「{desk}」"
