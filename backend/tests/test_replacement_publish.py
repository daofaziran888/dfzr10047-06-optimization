"""替换发布状态一致性验收：5 行旧件、6 行新件、迟到回执、中断恢复与幂等。"""
from __future__ import annotations

import pytest

from app.services.replacement_publish import ReplacementPublishService
from app.services.result_deliver import ResultDeliverService
from app.store import store


@pytest.fixture()
def service():
    store.reload_seed()
    svc = ReplacementPublishService()
    svc.ensure_demo_scenario()
    yield svc
    store.reload_seed()


def test_late_old_receipt_cannot_become_new_success(service):
    ok, _msg, pub = service.submit_replacement("RT-PUB-56", at="t1")
    assert ok is True
    assert pub["旧件行数"] == 5
    assert pub["新件行数"] == 6

    ok, _msg, old = service.register_old_receipt(deliver_no="RD-PUB-56-OLD", at="t2")
    assert ok is True
    assert old["status"] == "迟到确认（未生效）"
    assert old["生效状态"] == "stale_receipt_rejected"

    ok, _msg, interrupted = service.confirm_publication(pub["发布编号"], interrupt=True, at="t3")
    assert ok is False
    assert interrupted["confirmation_state"] == "interrupted"
    task = service.find_task("RT-PUB-56")
    assert task["status"] == "执行中"

    ok, _msg, done = service.reconcile_publication(pub["发布编号"], at="t4")
    assert ok is True
    assert done["status"] == "真正完成替换"
    assert service.find_task("RT-PUB-56")["status"] == "已完成"

    claim = service.peek_next_claimable_result(round_no="RT-PUB-56")
    assert claim is not None
    assert claim["row_count"] == 6
    assert claim["round_no"] == "RT-PUB-56"
    assert len(claim["rows"]) == 6

    totals = ResultDeliverService().delivered_rows_by_target()
    assert totals[pub["目标位置"]] == 6

    receipt = service.get_receipt(done["发布回执编号"])
    assert receipt["round_no"] == "RT-PUB-56"
    assert receipt["associations"]["原次送达"] == "RD-PUB-56-OLD"
    assert receipt["old_delivery"]["投递行数"] == "5"
    assert receipt["new_delivery"]["投递行数"] == "6"
    assert receipt["links"]["reparse_task"].startswith("/reparse_task?")
    assert service.verify_consistency("RT-PUB-56")["consistent"] is True


def test_duplicate_submission_writes_one_delivery_and_receipt_reregister_does_not_publish(service):
    ok, _msg, first = service.submit_replacement("RT-PUB-56", at="t1")
    assert ok is True
    ok, _msg, second = service.submit_replacement("RT-PUB-56", at="t2")
    assert ok is True
    assert second["发布编号"] == first["发布编号"]
    assert second["幂等命中次数"] == 1

    new_rows = [
        row for row in store.rows("result_deliver")
        if row.get("发布编号") == first["发布编号"]
    ]
    assert len(new_rows) == 1

    before = len(store.rows("replacement_publication"))
    service.register_old_receipt(deliver_no="RD-PUB-56-OLD")
    service.register_old_receipt(deliver_no="RD-PUB-56-OLD")
    assert len(store.rows("replacement_publication")) == before

    ok, _msg, pub = service.confirm_publication(first["发布编号"])
    assert ok is True
    assert pub["有效投递编号"] == first["新投递编号"]


def test_historical_confirmed_delivery_keeps_original_data(service):
    # 把旧件模拟成发布前已经确认送达的历史回执。
    old = service.find_delivery("RD-PUB-56-OLD")
    old["status"] = "已送达"
    old["投递结论"] = "历史成功送达 5 行，不得覆盖"
    old["投递时间"] = "2026-11-26T08:00:00"

    ok, _msg, pub = service.submit_replacement("RT-PUB-56")
    assert ok is True
    original_snapshot = pub and old["原始投递快照"]
    assert original_snapshot["投递结论"] == "历史成功送达 5 行，不得覆盖"

    service.register_old_receipt(deliver_no="RD-PUB-56-OLD")
    assert old["status"] == "已送达"
    assert old["投递行数"] == "5"
    assert old["投递结论"] == "历史成功送达 5 行，不得覆盖"
    assert old["生效状态"] == "historical_receipt_preserved"

    ok, _msg, done = service.confirm_publication(pub["发布编号"])
    assert ok is True
    deliver_svc = ResultDeliverService()
    assert deliver_svc.delivered_rows_by_target()[pub["目标位置"]] == 6
    assert deliver_svc.historical_delivered_rows_by_target()[pub["目标位置"]] == 11


def test_recover_round_returns_same_round_and_claimable_six_rows(service):
    service.submit_replacement("RT-PUB-56")
    pub = service.console(round_no="RT-PUB-56")["rounds"][0]["latest_publication"]
    service.confirm_publication(pub["发布编号"], interrupt=True)

    detail = service.recover_round("RT-PUB-56")
    assert detail["round_no"] == "RT-PUB-56"
    assert detail["states"]["replaced"] is True
    assert detail["next_claimable"]["row_count"] == 6
