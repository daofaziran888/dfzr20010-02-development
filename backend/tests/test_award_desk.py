"""颁奖批次与领证签收测试：颁奖视图、领奖资格、签收核销、批次调整与实物交接。"""
from __future__ import annotations

import importlib
import os
import sys
from unittest.mock import patch

import pytest


@pytest.fixture
def fresh_store(tmp_path):
    """为每个测试创建独立的临时数据库。"""
    db_path = str(tmp_path / "test.sqlite3")

    for key in list(sys.modules):
        if key.startswith("app.") or key == "app":
            del sys.modules[key]

    with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
        import app.store as mod_store
        mod_store.store = mod_store.Store()

        import app.services.base
        import app.services

        names = [
            "athlete", "award", "award_batch", "certificate", "contingency",
            "equipment", "legacy", "match_slot", "media_broadcast", "protest",
            "ranking", "referee", "score_entry", "sport_event", "summary",
            "team_roster", "timeline", "venue_plan", "volunteer",
        ]
        for n in names:
            importlib.reload(importlib.import_module(f"app.services.{n}"))
        importlib.reload(importlib.import_module("app.services"))

        yield mod_store.store


def _make_cert(fresh_store, winner="王飞人", batch="第一批次", cert_type="冠军证书"):
    """登记一张证书并确认印制，返回证书记录。"""
    from app.services.certificate import CertificateService
    svc = CertificateService()
    entry, missing = svc.create_entry({
        "证书类型": cert_type,
        "获得者": winner,
        "印制数量": "1",
        "颁奖批次": batch,
    })
    assert entry is not None, missing
    result, msg = svc.run_action(entry["id"], "确认印制")
    assert result is not None, msg
    return result


class TestAwardBatchView:
    """按颁奖批次核对的颁奖视图。"""

    def test_01_view_lists_batch_certificates(self, fresh_store):
        from app.services import service_for
        view = service_for("award_batch").collection_view(1)
        assert view is not None
        assert view["颁奖台"] == "颁奖台M"
        by_id = {item["证书ID"]: item for item in view["名单"]}
        # CERT-0001：已确认印制 + 已确认奖项 + 已确认选手 → 可领取
        assert by_id[1]["可领取"] is True
        assert by_id[1]["队列"] == "当前批次"
        assert by_id[1]["奖项名称"] == "男子100米冠军"
        # CERT-0002：未确认印制 → 不可领取
        assert by_id[2]["可领取"] is False
        assert "确认印制" in by_id[2]["不可领取原因"]
        assert view["汇总"]["可领取"] == 1

    def test_02_view_missing_batch(self, fresh_store):
        from app.services import service_for
        assert service_for("award_batch").collection_view(999) is None

    def test_03_eligibility_needs_confirmed_award_and_athlete(self, fresh_store):
        from app.services import service_for
        from app.services.award import AwardService
        from app.services.certificate import CertificateService

        # 李快跑是已确认选手但没有奖项 → 无领奖资格
        cert = _make_cert(fresh_store, winner="李快跑")
        view = service_for("award_batch").collection_view(1)
        item = next(i for i in view["名单"] if i["证书ID"] == cert["id"])
        assert item["可领取"] is False
        assert "奖项" in item["不可领取原因"]

        # 孙投掷有待确认运动员档案；补上已确认奖项后仍因选手未确认而无资格
        award, _ = AwardService().create_entry({
            "奖项名称": "男子铅球冠军", "奖励类别": "金牌", "颁发对象": "孙投掷",
        })
        result, msg = AwardService().run_action(award["id"], "确认奖项")
        assert result is not None, msg
        cert2 = _make_cert(fresh_store, winner="孙投掷")
        view = service_for("award_batch").collection_view(1)
        item2 = next(i for i in view["名单"] if i["证书ID"] == cert2["id"])
        assert item2["可领取"] is False
        assert "选手" in item2["不可领取原因"]

        # 签收接口同样拒绝无资格记录
        result, msg = CertificateService().run_action(
            cert2["id"], "领证签收", {"签收人": "孙投掷", "证书编号": "C-900"})
        assert result is None
        assert "选手" in msg


class TestCollectionSign:
    """领证签收：确认印制后的独立动作，对照核发批次核销。"""

    def test_04_sign_only_after_print_confirmed(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        entry, _ = svc.create_entry({
            "证书类型": "冠军证书", "获得者": "王飞人",
            "印制数量": "1", "颁奖批次": "第一批次",
        })
        # 草稿状态不能签收
        result, msg = svc.run_action(entry["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-101"})
        assert result is None
        assert "确认印制" in msg
        # 待确认状态仍不能签收
        svc.run_action(entry["id"], "提交确认")
        result, msg = svc.run_action(entry["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-101"})
        assert result is None
        assert "确认印制" in msg
        # 确认印制后签收成功
        svc.run_action(entry["id"], "确认印制")
        result, msg = svc.run_action(entry["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-101"})
        assert result is not None, msg
        assert result["status"] == "已确认"
        assert result["签收状态"] == "已签收"
        assert result["签收人"] == "王飞人"
        assert result["证书编号"] == "C-101"
        assert result["签收批次"] == "第一批次"
        assert result["签收台"] == "颁奖台M"
        assert result["pending"] is False

    def test_05_sign_requires_batch_issued(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        entry, _ = svc.create_entry({
            "证书类型": "参赛证书", "获得者": "王飞人",
            "印制数量": "1", "颁奖批次": "第三批次",
        })
        svc.run_action(entry["id"], "确认印制")
        result, msg = svc.run_action(entry["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-102"})
        assert result is None
        assert "尚未核发" in msg

    def test_06_sign_only_once(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        cert = _make_cert(fresh_store)
        result, msg = svc.run_action(cert["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-103"})
        assert result is not None, msg
        # 同一张证书只能核销一次，换签收人、换编号、换颁奖台都不行
        for values in [
            {"签收人": "王飞人", "证书编号": "C-103"},
            {"签收人": "代领人", "证书编号": "C-104"},
            {"签收人": "王飞人", "证书编号": "C-105", "颁奖台": "颁奖台N"},
        ]:
            again, msg = svc.run_action(cert["id"], "领证签收", values)
            assert again is None
            assert "重复核销" in msg

    def test_07_sign_requires_signer_and_serial(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        cert = _make_cert(fresh_store)
        result, msg = svc.run_action(cert["id"], "领证签收", {"证书编号": "C-106"})
        assert result is None
        assert "签收人" in msg
        result, msg = svc.run_action(cert["id"], "领证签收", {"签收人": "王飞人"})
        assert result is None
        assert "证书编号" in msg

    def test_08_serial_number_unique(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        first = _make_cert(fresh_store)
        second = _make_cert(fresh_store)
        result, msg = svc.run_action(first["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-107"})
        assert result is not None, msg
        result, msg = svc.run_action(second["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-107"})
        assert result is None
        assert "C-107" in msg

    def test_09_signed_slip_keeps_batch_and_signer(self, fresh_store):
        from app.services import service_for
        from app.services.certificate import CertificateService
        svc = CertificateService()
        cert = _make_cert(fresh_store)
        result, _ = svc.run_action(cert["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-108"})
        assert result is not None
        # 已签收的联单保留当时的颁奖批次和签收人，改批被拒绝
        changed, msg = svc.run_action(cert["id"], "调整批次", {"颁奖批次": "第二批次"})
        assert changed is None
        assert "已签收" in msg
        kept = svc.get_entry(cert["id"])
        assert kept["签收批次"] == "第一批次"
        assert kept["签收人"] == "王飞人"
        # 联单仍挂在签收时的批次视图里
        view = service_for("award_batch").collection_view(1)
        item = next(i for i in view["名单"] if i["证书ID"] == cert["id"])
        assert item["队列"] == "已签收联单"
        assert item["签收人"] == "王飞人"
        assert item["证书编号"] == "C-108"


class TestRebatchAndHandover:
    """批次调整与实物交接：C18 场景。"""

    def test_10_rebatch_keeps_custody_and_old_desk_continues(self, fresh_store):
        """C18：原台 M 已拿到实物未签收，新台 N 受理改批。

        原台可以把已交到手的证书办完；纸件没交给新台时，
        新台不能凭批次上出现该证直接核销。
        """
        from app.services import service_for
        from app.services.certificate import CertificateService
        svc = CertificateService()
        cert = _make_cert(fresh_store)
        assert cert["保管台"] == "颁奖台M"

        # 新台 N 受理改批：批次变更，实物保管台不动
        moved, msg = svc.run_action(cert["id"], "调整批次", {"颁奖批次": "第二批次"})
        assert moved is not None, msg
        assert moved["颁奖批次"] == "第二批次"
        assert moved["保管台"] == "颁奖台M"

        # 新队列可见但不可核销：实物未交接
        view_n = service_for("award_batch").collection_view(2)
        item_n = next(i for i in view_n["名单"] if i["证书ID"] == cert["id"])
        assert item_n["队列"] == "当前批次"
        assert item_n["可领取"] is False
        assert "颁奖台M" in item_n["不可领取原因"]

        denied, msg = svc.run_action(cert["id"], "领证签收", {
            "签收人": "王飞人", "证书编号": "C-18", "颁奖台": "颁奖台N"})
        assert denied is None
        assert "颁奖台M" in msg

        # 旧队列仍在办：原台可接续未办完的签收
        view_m = service_for("award_batch").collection_view(1)
        item_m = next(i for i in view_m["名单"] if i["证书ID"] == cert["id"])
        assert item_m["队列"] == "在办实物"
        assert item_m["可领取"] is True

        # 原台 M 在领证人面前办完签收，联单落下当时的批次
        signed, msg = svc.run_action(cert["id"], "领证签收", {
            "签收人": "王飞人", "证书编号": "C-18", "颁奖台": "颁奖台M"})
        assert signed is not None, msg
        assert signed["签收批次"] == "第二批次"
        assert signed["签收台"] == "颁奖台M"

        # 同一张证书在新旧队列同时可见，也只能核销这一次
        again, msg = svc.run_action(cert["id"], "领证签收", {
            "签收人": "王飞人", "证书编号": "C-18", "颁奖台": "颁奖台N"})
        assert again is None
        assert "重复核销" in msg

        # 联单保留在当时核发的批次视图中
        view_n2 = service_for("award_batch").collection_view(2)
        slip = next(i for i in view_n2["名单"] if i["证书ID"] == cert["id"])
        assert slip["队列"] == "已签收联单"
        assert slip["签收批次"] == "第二批次"
        assert slip["签收人"] == "王飞人"

    def test_11_handover_enables_new_desk(self, fresh_store):
        """实物交接给新台后，新台才能办理签收。"""
        from app.services.certificate import CertificateService
        svc = CertificateService()
        cert = _make_cert(fresh_store)
        svc.run_action(cert["id"], "调整批次", {"颁奖批次": "第二批次"})

        handed, msg = svc.run_action(cert["id"], "交接实物")
        assert handed is not None, msg
        assert handed["保管台"] == "颁奖台N"

        signed, msg = svc.run_action(cert["id"], "领证签收", {
            "签收人": "王飞人", "证书编号": "C-201", "颁奖台": "颁奖台N"})
        assert signed is not None, msg
        assert signed["签收台"] == "颁奖台N"
        assert signed["签收批次"] == "第二批次"

    def test_12_rebatch_requires_issued_batch(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        cert = _make_cert(fresh_store)
        # 目标批次不存在
        result, msg = svc.run_action(cert["id"], "调整批次", {"颁奖批次": "不存在批次"})
        assert result is None
        assert "不存在" in msg
        # 目标批次未核发
        result, msg = svc.run_action(cert["id"], "调整批次", {"颁奖批次": "第三批次"})
        assert result is None
        assert "尚未核发" in msg
        # 目标与当前相同
        result, msg = svc.run_action(cert["id"], "调整批次", {"颁奖批次": "第一批次"})
        assert result is None
        assert "已登记" in msg
        # 缺少目标批次
        result, msg = svc.run_action(cert["id"], "调整批次", {})
        assert result is None
        assert "目标批次" in msg

    def test_13_handover_guards(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        cert = _make_cert(fresh_store)
        # 实物已在批次所属颁奖台
        result, msg = svc.run_action(cert["id"], "交接实物")
        assert result is None
        assert "无需交接" in msg
        # 已签收证书不能再交接
        svc.run_action(cert["id"], "领证签收", {"签收人": "王飞人", "证书编号": "C-301"})
        result, msg = svc.run_action(cert["id"], "交接实物")
        assert result is None
        assert "已签收" in msg

    def test_14_register_into_batch_validates_and_sets_custody(self, fresh_store):
        from app.services.certificate import CertificateService
        svc = CertificateService()
        # 登记发放到不存在的批次被拒绝
        entry, missing = svc.create_entry({
            "证书类型": "冠军证书", "获得者": "王飞人",
            "印制数量": "1", "颁奖批次": "不存在批次",
        })
        assert entry is None
        assert "不存在" in missing[0]
        # 正常登记发放：保管台默认批次颁奖台
        entry, missing = svc.create_entry({
            "证书类型": "冠军证书", "获得者": "王飞人",
            "印制数量": "1", "颁奖批次": "第一批次",
        })
        assert entry is not None
        assert entry["颁奖批次"] == "第一批次"
        assert entry["保管台"] == "颁奖台M"


class TestAwardBatchModule:
    """颁奖批次模块自身的登记与核发。"""

    def test_15_create_and_issue_batch(self, fresh_store):
        from app.services.award_batch import AwardBatchService
        svc = AwardBatchService()
        entry, missing = svc.create_entry({
            "批次名称": "第四批次", "颁奖台": "颁奖台Q", "证书类型": "冠军证书",
        })
        assert entry is not None
        assert entry["status"] == "草稿"
        # 批次名称唯一
        dup, missing = svc.create_entry({"批次名称": "第四批次", "颁奖台": "颁奖台Q"})
        assert dup is None
        assert "已存在" in missing[0]
        # 核发批次
        result, msg = svc.run_action(entry["id"], "核发批次")
        assert result is not None, msg
        assert result["status"] == "已确认"
