"""重解析替换发布控制台接口。

通用资源接口仍负责列表/登记/普通动作；本路由只承载需要幂等键、中断模拟和
目标回执核对的发布聚合。路由保持薄层，所有状态判断在领域服务中。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query

from app.services.replacement_publish import replacement_publish_service as svc

router = APIRouter(tags=["重解析替换发布控制台"])


@router.get("/console")
def console(
    round_no: str | None = Query(default=None),
    publication_no: str | None = Query(default=None),
    receipt_no: str | None = Query(default=None),
) -> dict[str, Any]:
    return svc.console(
        round_no=round_no,
        publication_no=publication_no,
        receipt_no=receipt_no,
    )


@router.post("/ensure-demo")
def ensure_demo() -> dict[str, Any]:
    return svc.ensure_demo_scenario()


@router.get("/rounds/{round_ref}")
def round_detail(round_ref: str) -> dict[str, Any]:
    return svc.round_detail(round_ref)


@router.get("/receipts/{receipt_ref}")
def receipt(receipt_ref: str) -> dict[str, Any]:
    data = svc.get_receipt(receipt_ref)
    return data or {"found": False, "receipt_no": receipt_ref}


@router.get("/receipt")
def receipt_by_query(receipt_no: str = Query(...)) -> dict[str, Any]:
    data = svc.get_receipt(receipt_no)
    return data or {"found": False, "receipt_no": receipt_no}


@router.get("/receipts")
def receipts_by_query(receipt_no: str = Query(...)) -> dict[str, Any]:
    return receipt_by_query(receipt_no)


@router.post("/publications")
def submit_publication(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    round_ref = payload.get("round_ref") or payload.get("round_no") or payload.get("轮次编号")
    ok, message, publication = svc.submit_replacement(
        str(round_ref),
        publication_no=payload.get("publication_no"),
        idempotency_key=payload.get("idempotency_key"),
        candidate_no=payload.get("candidate_no"),
        old_deliver_no=payload.get("old_deliver_no"),
        target_path=payload.get("target_path"),
        new_rows=payload.get("new_rows"),
        new_columns=payload.get("new_columns"),
        new_row_count=payload.get("new_row_count"),
        at=payload.get("at"),
        operator=str(payload.get("operator") or "值班员"),
    )
    return {"ok": ok, "message": message, "publication": publication}


@router.post("/publications/{pub_ref}/old-receipt")
def old_receipt(pub_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    pub = svc.find_publication(pub_ref)
    receipt_ref = (
        payload.get("receipt_ref")
        or payload.get("deliver_no")
        or payload.get("receipt_no")
        or (pub or {}).get("旧投递编号")
    )
    ok, message, delivery = svc.register_old_receipt(
        str(receipt_ref),
        deliver_no=payload.get("deliver_no"),
        receipt_no=payload.get("receipt_no"),
        at=payload.get("at"),
        source=str(payload.get("source") or "目标写入窗口补录"),
    )
    return {"ok": ok, "message": message, "delivery": delivery}


@router.post("/receipts/{receipt_ref}/register")
def register_receipt(receipt_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ok, message, delivery = svc.register_old_receipt(
        receipt_ref,
        at=payload.get("at"),
        source=str(payload.get("source") or "回执补登记"),
    )
    return {"ok": ok, "message": message, "delivery": delivery}


@router.post("/publications/{pub_ref}/confirm")
def confirm_publication(pub_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ok, message, publication = svc.confirm_publication(
        pub_ref,
        interrupt=bool(payload.get("interrupt", False)),
        at=payload.get("at"),
    )
    return {"ok": ok, "message": message, "publication": publication}


@router.post("/publications/{pub_ref}/reconcile")
def reconcile_publication(pub_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ok, message, publication = svc.reconcile_publication(pub_ref, at=payload.get("at"))
    return {"ok": ok, "message": message, "publication": publication}


@router.post("/publications/{pub_ref}/resume")
def resume_publication(pub_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ok, message, publication = svc.resume_publication(pub_ref, at=payload.get("at"))
    return {"ok": ok, "message": message, "publication": publication}


@router.post("/rounds/{round_ref}/recover")
def recover_round(round_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return svc.recover_round(round_ref, at=payload.get("at"))


@router.get("/next-claimable")
def next_claimable(
    target_path: str | None = Query(default=None),
    round_no: str | None = Query(default=None),
) -> dict[str, Any]:
    result = svc.peek_next_claimable_result(target_path=target_path, round_no=round_no)
    return {"claimable": result is not None, "result": result}


@router.get("/target-content")
def target_content(target_path: str = Query(...)) -> dict[str, Any]:
    target = svc.find_target(target_path)
    return {"found": target is not None, "target": target}


@router.post("/claim-next")
def claim_next(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ok, message, result = svc.claim_next_result(
        target_path=payload.get("target_path"),
        round_no=payload.get("round_no"),
        operator=str(payload.get("operator") or "值班员"),
        at=payload.get("at"),
    )
    return {"ok": ok, "message": message, "result": result}


@router.get("/consistency")
def consistency(round_no: str | None = Query(default=None)) -> dict[str, Any]:
    return svc.verify_consistency(round_no)
