"""替换发布一致性协调器。

这里把“重解析候选 → 替换发布 → 结果投递/目标写入 → 回执核对 → 同轮恢复”
放在同一个领域对象中裁决。路由层只做参数搬运，状态流转和幂等边界均在本模块。

关键约束：
* 同一发布编号/幂等键重复提交，只允许产生一份新投递；
* 目标按单调修订版本认结果，旧件迟到回执只能留证，不能成为目标当前版本；
* 任务“已完成”必须晚于目标受理与新投递归档，避免目标替换和任务状态不一致；
* 确认请求中断后，凭同一发布编号查询目标真实回执并恢复。
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime
from typing import Any

from app.store import store

# 确认页三类必须可区分的状态。文案直接作为接口状态，便于页面与验收口径一致。
OLD_PENDING_STATE = "旧件未确认"
TARGET_PENDING_STATE = "目标尚待核对"
REPLACED_STATE = "真正完成替换"
INTERRUPTED_STATE = "确认请求中断"

PUBLICATION_TABLE = "replacement_publication"
CANDIDATE_TABLE = "reparse_candidate"
TARGET_TABLE = "replace_target"
CLAIM_TABLE = "result_claim"

DEMO_ROUND = "RT-PUB-56"
DEMO_TARGET = "/data/cooked/reparse-pub/RT-PUB-56/replacement-window.csv"
DEMO_OLD_DELIVER = "RD-PUB-56-OLD"
DEMO_NEW_CANDIDATE = "RC-PUB-56-NEW"

_LOCK = threading.RLock()


def now_text(value: str | None = None) -> str:
    return value or datetime.now().isoformat(timespec="seconds")


def digest_content(columns: list[str], rows: list[dict[str, Any]]) -> str:
    raw = json.dumps(
        {"columns": columns, "rows": rows}, ensure_ascii=False, sort_keys=True
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()[:24]


def demo_result_rows(prefix: str, count: int) -> list[dict[str, Any]]:
    """生成可独立回查字段和行数的演示结果。"""
    return [
        {
            "row_no": i + 1,
            "rec_id": f"{prefix}-{i + 1:03d}",
            "data_value": f"{prefix.lower()}-value-{i + 1}",
            "payload_bytes": 1024 * (i + 1),
            "parse_round": DEMO_ROUND if prefix == "NEW" else f"{DEMO_ROUND}-OLD",
        }
        for i in range(count)
    ]


DEMO_COLUMNS = ["row_no", "rec_id", "data_value", "payload_bytes", "parse_round"]


class ReplacementPublishService:
    """维护替换发布、目标围栏、回执核对和可领取结果。"""

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------
    def _rows(self, table: str) -> list[dict[str, Any]]:
        return store.rows(table)

    @staticmethod
    def _next_id(rows: list[dict[str, Any]]) -> int:
        return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1

    @staticmethod
    def _int(value: Any, default: int = 0) -> int:
        try:
            return int(str(value))
        except (TypeError, ValueError):
            return default

    def _find_by(self, table: str, **criteria: Any) -> dict[str, Any] | None:
        for row in self._rows(table):
            if all(str(row.get(key)) == str(value) for key, value in criteria.items()):
                return row
        return None

    def find_task(self, round_ref: str | int) -> dict[str, Any] | None:
        ref = str(round_ref)
        for task in self._rows("reparse_task"):
            if str(task.get("重解析编号")) == ref or str(task.get("轮次编号")) == ref:
                return task
        if ref.isdigit():
            return store.find("reparse_task", int(ref))
        return None

    def find_publication(self, ref: str | int) -> dict[str, Any] | None:
        text = str(ref)
        for pub in self._rows(PUBLICATION_TABLE):
            if text in {
                str(pub.get("id")),
                str(pub.get("发布编号")),
                str(pub.get("幂等键")),
                str(pub.get("发布回执编号")),
                str(pub.get("新回执编号")),
            }:
                return pub
        return None

    def find_delivery(self, ref: str) -> dict[str, Any] | None:
        for row in self._rows("result_deliver"):
            if ref in {
                str(row.get("投递记录编号")),
                str(row.get("回执编号")),
                str(row.get("发布回执编号")),
                str(row.get("新轮回执编号")),
                str(row.get("原回执编号")),
            }:
                return row
        return None

    def find_target(self, target_path: str) -> dict[str, Any] | None:
        return self._find_by(TARGET_TABLE, **{"目标位置": target_path})

    def _append_event(self, aggregate: dict[str, Any], event: str) -> None:
        events = aggregate.setdefault("流转事件", [])
        events.append({"time": now_text(), "event": event})
        aggregate["updated_at"] = now_text()

    # ------------------------------------------------------------------
    # 演示场景与查询
    # ------------------------------------------------------------------
    def ensure_demo_scenario(self) -> dict[str, Any]:
        """幂等构造“旧件 5 行待确认、新件 6 行候选、目标窗口开放”的场景。"""
        with _LOCK:
            task = self.find_task(DEMO_ROUND)
            if task is None:
                task_rows = self._rows("reparse_task")
                task = {
                    "id": self._next_id(task_rows),
                    "status": "执行中",
                    "pending": True,
                    "abnormal": False,
                    "重解析编号": DEMO_ROUND,
                    "关联批次": "FI-PUB-56",
                    "重解析原因": "发布一致性演练：旧件 5 行尚未确认，替换件 6 行等待发布",
                    "覆盖策略": "被新记录替代",
                    "起始位点": "2026-11-26T09:00:00",
                    "截止位点": "2026-11-26T10:00:00",
                    "受影响投递数": "1",
                    "受影响批次": "FI-PUB-56",
                    "目标位置": DEMO_TARGET,
                    "旧投递编号": DEMO_OLD_DELIVER,
                    "新候选编号": DEMO_NEW_CANDIDATE,
                    "轮次编号": DEMO_ROUND,
                    "替换确认状态": OLD_PENDING_STATE,
                    "重解析结论": "",
                }
                task_rows.append(task)

            old = self.find_delivery(DEMO_OLD_DELIVER)
            if old is None:
                old_rows = self._rows("result_deliver")
                old_content = demo_result_rows("OLD", 5)
                old = {
                    "id": self._next_id(old_rows),
                    "status": "待确认",
                    "pending": True,
                    "abnormal": False,
                    "投递记录编号": DEMO_OLD_DELIVER,
                    "关联契约": "OC-PUB-56",
                    "目标位置": DEMO_TARGET,
                    "投递行数": "5",
                    "投递格式": "csv",
                    "重试次数": "0",
                    "投递结论": "旧件 5 行已在目标写入窗口，回执尚未确认",
                    "投递时间": "",
                    "回执编号": "RCP-PUB-56-OLD",
                    "回执状态": OLD_PENDING_STATE,
                    "轮次编号": DEMO_ROUND,
                    "发布修订版本": 1,
                    "是否当前目标版本": "待围栏核对",
                    "内容列": DEMO_COLUMNS,
                    "内容行": old_content,
                    "字段数": str(len(DEMO_COLUMNS)),
                }
                old_rows.append(old)

            candidate = self._find_by(CANDIDATE_TABLE, **{"候选编号": DEMO_NEW_CANDIDATE})
            if candidate is None:
                candidates = self._rows(CANDIDATE_TABLE)
                new_content = demo_result_rows("NEW", 6)
                candidate = {
                    "id": self._next_id(candidates),
                    "status": "待确认替换",
                    "pending": True,
                    "abnormal": False,
                    "候选编号": DEMO_NEW_CANDIDATE,
                    "轮次编号": DEMO_ROUND,
                    "关联契约": "OC-PUB-56",
                    "目标位置": DEMO_TARGET,
                    "候选行数": "6",
                    "字段数": str(len(DEMO_COLUMNS)),
                    "内容列": DEMO_COLUMNS,
                    "内容行": new_content,
                    "内容摘要": digest_content(DEMO_COLUMNS, new_content),
                }
                candidates.append(candidate)

            target = self.find_target(DEMO_TARGET)
            if target is None:
                targets = self._rows(TARGET_TABLE)
                target = {
                    "id": self._next_id(targets),
                    "status": "写入窗口开放",
                    "pending": True,
                    "abnormal": False,
                    "目标位置": DEMO_TARGET,
                    "写入窗口状态": "开放",
                    "write_state": "等待替换发布",
                    "current_revision": 1,
                    "active_revision": 0,
                    "active_publication_no": "",
                    "active_receipt_no": "",
                    "active_deliver_no": "",
                    "active_row_count": 0,
                    "pending_revision": 0,
                    "actual_content": None,
                    "accepted_receipts": [],
                    "stale_receipts": [],
                }
                targets.append(target)

            return self.console(round_no=DEMO_ROUND)

    def console(self, *, round_no: str | None = None,
                publication_no: str | None = None,
                receipt_no: str | None = None) -> dict[str, Any]:
        with _LOCK:
            publications = list(reversed(self._rows(PUBLICATION_TABLE)))
            if round_no:
                publications = [
                    p for p in publications if str(p.get("轮次编号")) == str(round_no)
                ]
            selected = None
            if publication_no:
                selected = self.find_publication(publication_no)
            elif receipt_no:
                selected = self.find_publication(receipt_no)

            rounds = []
            tasks = self._rows("reparse_task")
            if round_no:
                task = self.find_task(round_no)
                tasks = [task] if task else []
            for task in tasks:
                round_ref = str(task.get("重解析编号") or task.get("轮次编号") or "")
                if not round_ref:
                    continue
                rounds.append(self.round_detail(round_ref))

            return {
                "rounds": rounds,
                "publications": publications,
                "candidates": list(reversed(self._rows(CANDIDATE_TABLE))),
                "targets": list(reversed(self._rows(TARGET_TABLE))),
                "next_claimable": self.peek_next_claimable_result(round_no=round_no),
                "selected_publication": selected,
                "receipt": self.get_receipt(receipt_no) if receipt_no else None,
                "consistency": self.verify_consistency(round_no),
                "states": {
                    "old_pending": OLD_PENDING_STATE,
                    "target_pending": TARGET_PENDING_STATE,
                    "replaced": REPLACED_STATE,
                    "interrupted": INTERRUPTED_STATE,
                },
            }

    def round_detail(self, round_ref: str | int) -> dict[str, Any]:
        task = self.find_task(round_ref)
        if task is None:
            return {"round_no": str(round_ref), "found": False}
        round_no = str(task.get("重解析编号"))
        pubs = [
            p for p in self._rows(PUBLICATION_TABLE)
            if str(p.get("轮次编号")) == round_no
        ]
        candidates = [
            c for c in self._rows(CANDIDATE_TABLE)
            if str(c.get("轮次编号")) == round_no
        ]
        deliveries = [
            d for d in self._rows("result_deliver")
            if str(d.get("轮次编号")) == round_no
        ]
        target_path = str(task.get("目标位置") or (pubs[-1].get("目标位置") if pubs else ""))
        target = self.find_target(target_path) if target_path else None
        old_pending = any(
            str(d.get("轮次编号")) == round_no
            and (
                d.get("status") == "待确认"
                or d.get("回执状态") == OLD_PENDING_STATE
            )
            for d in deliveries
        )
        latest = pubs[-1] if pubs else None
        target_accepted = bool(
            latest and target
            and target.get("active_publication_no") == latest.get("发布编号")
        )
        replaced = bool(latest and latest.get("confirmation_state") == "replaced")
        return {
            "found": True,
            "round_no": round_no,
            "task": task,
            "publications": pubs,
            "latest_publication": latest,
            "candidates": candidates,
            "deliveries": deliveries,
            "target": target,
            "next_claimable": self.peek_next_claimable_result(round_no=round_no),
            "states": {
                "old_unconfirmed": old_pending,
                "target_unverified": bool(latest and not target_accepted and not replaced),
                "replaced": replaced,
                "interrupted": bool(latest and latest.get("confirmation_state") == "interrupted"),
            },
        }

    # ------------------------------------------------------------------
    # 替换发布与幂等投递
    # ------------------------------------------------------------------
    def _resolve_new_content(
        self,
        round_no: str,
        candidate_no: str | None,
        new_rows: list[dict[str, Any]] | None,
        new_columns: list[str] | None,
        new_row_count: int | None,
    ) -> tuple[list[str], list[dict[str, Any]], dict[str, Any] | None, str]:
        candidate = None
        if candidate_no:
            candidate = self._find_by(CANDIDATE_TABLE, **{"候选编号": candidate_no})
        if candidate is None:
            candidate = self._find_by(CANDIDATE_TABLE, **{"轮次编号": round_no})

        if new_rows is not None:
            columns = list(new_columns or (list(new_rows[0].keys()) if new_rows else []))
            return columns, list(new_rows), candidate, str(candidate.get("候选编号") or "") if candidate else ""

        if candidate is not None:
            columns = list(candidate.get("内容列") or [])
            rows = list(candidate.get("内容行") or [])
            return columns, rows, candidate, str(candidate.get("候选编号") or "")

        count = self._int(new_row_count, 6)
        columns = list(new_columns or DEMO_COLUMNS)
        rows = demo_result_rows("NEW", count)
        return columns, rows, None, ""

    def submit_replacement(
        self,
        round_ref: str | int,
        *,
        publication_no: str | None = None,
        idempotency_key: str | None = None,
        candidate_no: str | None = None,
        old_deliver_no: str | None = None,
        target_path: str | None = None,
        new_rows: list[dict[str, Any]] | None = None,
        new_columns: list[str] | None = None,
        new_row_count: int | None = None,
        at: str | None = None,
        operator: str = "值班员",
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """提交同一轮次的替换发布；同幂等键重放只返回原发布。"""
        with _LOCK:
            timestamp = now_text(at)
            task = self.find_task(round_ref)
            if task is None:
                return False, f"重解析轮次 {round_ref} 不存在", None
            round_no = str(task.get("重解析编号"))

            old_no = old_deliver_no or str(task.get("旧投递编号") or "")
            old = self.find_delivery(old_no) if old_no else None
            if old is None:
                # 兼容调用方只给轮次的情况：取该轮 revision=1 的旧件。
                for delivery in self._rows("result_deliver"):
                    if str(delivery.get("轮次编号")) == round_no and self._int(delivery.get("发布修订版本"), 1) == 1:
                        old = delivery
                        old_no = str(old.get("投递记录编号"))
                        break
            if old is None:
                return False, f"轮次 {round_no} 找不到尚未确认的旧件投递", None

            target_location = target_path or str(old.get("目标位置") or task.get("目标位置") or "")
            if not target_location:
                return False, "替换发布缺少受影响目标位置", None

            columns, rows, candidate, resolved_candidate_no = self._resolve_new_content(
                round_no, candidate_no or str(task.get("新候选编号") or ""),
                new_rows, new_columns, new_row_count,
            )
            if not rows:
                return False, "替换件没有可写入目标的实际内容", None

            content_key = "|".join([
                round_no, target_location, old_no,
                resolved_candidate_no or f"rows:{len(rows)}:{digest_content(columns, rows)}",
            ])
            idempotency_key = idempotency_key or content_key
            existing = self.find_publication(publication_no or "") if publication_no else None
            if existing is None:
                existing = self._find_by(PUBLICATION_TABLE, **{"幂等键": idempotency_key})
            if existing is None:
                # 即使调用方第二次没带显式幂等键，相同轮次/目标/旧件/候选内容
                # 仍视为同一替换发布，避免双击产生第二份有效投递。
                existing = (
                    self._find_by(PUBLICATION_TABLE, **{"幂等键": content_key})
                    or self._find_by(PUBLICATION_TABLE, **{"内容幂等键": content_key})
                )
            if existing is not None:
                existing["幂等命中次数"] = self._int(existing.get("幂等命中次数")) + 1
                self._append_event(existing, f"重复提交被幂等边界接收，未新增投递（操作人：{operator}）")
                return True, (
                    f"替换发布 {existing.get('发布编号')} 已存在；"
                    "重复提交只保留一份有效投递"
                ), existing

            pubs = self._rows(PUBLICATION_TABLE)
            pub_no = publication_no or f"PUB-{round_no}-{self._next_id(pubs)}"
            receipt_no = f"RCP-{pub_no}"
            publish_receipt_no = f"PBR-{pub_no}"
            new_deliver_no = f"RD-{pub_no}-NEW"
            old_receipt_no = str(old.get("回执编号") or f"RCP-{old_no}")
            old["回执编号"] = old_receipt_no

            target = self.find_target(target_location)
            if target is None:
                targets = self._rows(TARGET_TABLE)
                target = {
                    "id": self._next_id(targets),
                    "status": "写入窗口开放",
                    "pending": True,
                    "abnormal": False,
                    "目标位置": target_location,
                    "写入窗口状态": "开放",
                    "write_state": "等待替换发布",
                    "current_revision": 1,
                    "active_revision": 0,
                    "active_publication_no": "",
                    "active_receipt_no": "",
                    "active_deliver_no": "",
                    "active_row_count": 0,
                    "pending_revision": 0,
                    "actual_content": None,
                    "accepted_receipts": [],
                    "stale_receipts": [],
                }
                targets.append(target)

            revision = max(
                self._int(target.get("current_revision"), 1),
                self._int(target.get("active_revision")),
                self._int(target.get("pending_revision")),
            ) + 1
            target["current_revision"] = revision
            target["pending_revision"] = revision
            target["写入窗口状态"] = "开放"

            # 在旧件可能被迟到确认改写前，冻结其原始投递数据用于证据回查。
            old.setdefault("原始投递快照", {
                key: value for key, value in old.items()
                if key not in {"原始投递快照", "流转事件"}
            })

            pub = {
                "id": self._next_id(pubs),
                "status": TARGET_PENDING_STATE,
                "pending": True,
                "abnormal": False,
                "confirmation_state": "target_pending",
                "替换状态": "待核对",
                "发布编号": pub_no,
                "幂等键": idempotency_key,
                "内容幂等键": content_key,
                "幂等命中次数": 0,
                "轮次编号": round_no,
                "重解析编号": round_no,
                "目标位置": target_location,
                "发布修订版本": revision,
                "旧投递编号": old_no,
                "旧回执编号": old_receipt_no,
                "旧件行数": self._int(old.get("投递行数"), len(old.get("内容行") or [])),
                "旧件状态": old.get("status"),
                "新候选编号": resolved_candidate_no,
                "新投递编号": new_deliver_no,
                "新回执编号": receipt_no,
                "发布回执编号": publish_receipt_no,
                "新件行数": len(rows),
                "字段数": len(columns),
                "内容列": columns,
                "内容摘要": digest_content(columns, rows),
                "目标受理": False,
                "目标受理状态": TARGET_PENDING_STATE,
                "确认请求状态": "已提交，等待核对",
                "有效投递编号": "",
                "下一次可领取编号": "",
                "下一次可领取行数": 0,
                "operator": operator,
                "created_at": timestamp,
                "updated_at": timestamp,
                "流转事件": [],
            }
            pubs.append(pub)

            # 结果投递模块接收替换发布记录；该方法按发布编号幂等。
            from app.services.result_deliver import ResultDeliverService
            ResultDeliverService().receive_replacement_publication(pub, columns, rows, timestamp)

            # 在受影响目标写入实际内容。此时只代表目标存储已见到写入，
            # 是否受理仍以目标回执/核对结果为准。
            target["actual_content"] = {
                "publication_no": pub_no,
                "revision": revision,
                "deliver_no": new_deliver_no,
                "receipt_no": receipt_no,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "digest": pub["内容摘要"],
                "written_at": timestamp,
            }
            target["actual_row_count"] = len(rows)
            target["actual_digest"] = pub["内容摘要"]
            target["write_state"] = "已写入实际内容_待目标受理"
            target["pending_publication_no"] = pub_no
            target["status"] = TARGET_PENDING_STATE

            old["关联新发布编号"] = pub_no
            old["关联新轮次"] = round_no
            old["关联新轮回执"] = receipt_no

            task["status"] = "执行中"
            task["pending"] = True
            task["替换确认状态"] = TARGET_PENDING_STATE
            task["当前发布编号"] = pub_no
            task["发布回执编号"] = publish_receipt_no
            task["当前目标位置"] = target_location
            task["目标受理"] = False
            self._append_event(pub, f"替换发布已提交，结果投递已接收，{len(rows)} 行实际内容写入目标窗口")
            return True, f"替换发布 {pub_no} 已提交，目标尚待核对", pub

    # ------------------------------------------------------------------
    # 旧回执补登记 / 迟到围栏
    # ------------------------------------------------------------------
    def register_old_receipt(
        self,
        receipt_ref: str | None = None,
        *,
        deliver_no: str | None = None,
        receipt_no: str | None = None,
        at: str | None = None,
        source: str = "目标写入窗口补录",
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """补登记原次送达回执；迟到旧回执只留证，不能发布或覆盖新轮。"""
        with _LOCK:
            ref = receipt_ref or deliver_no or receipt_no or ""
            delivery = self.find_delivery(str(ref)) if ref else None
            if delivery is None and receipt_no:
                delivery = self._find_by("result_deliver", **{"回执编号": receipt_no})
            if delivery is None:
                return False, f"原次送达回执对应投递 {ref} 不存在", None

            timestamp = now_text(at)
            already_registered = bool(delivery.get("回执登记时间"))
            # seed/历史数据可能没有“回执登记时间”，但状态已是已送达；同样属于
            # 不可改写的历史确认回执。
            historical_confirmed = delivery.get("status") == "已送达"
            original_conclusion = delivery.get("投递结论")
            if receipt_no:
                delivery["回执编号"] = receipt_no
            elif not delivery.get("回执编号"):
                delivery["回执编号"] = f"RCP-{delivery.get('投递记录编号')}"

            revision = self._int(delivery.get("发布修订版本"), 1)
            target_path = str(delivery.get("目标位置") or "")
            target = self.find_target(target_path) if target_path else None
            current_revision = revision
            if target is not None:
                current_revision = max(
                    self._int(target.get("active_revision")),
                    self._int(target.get("pending_revision")),
                    self._int((target.get("actual_content") or {}).get("revision")),
                )

            stale = target is not None and current_revision > revision
            publication = None
            pub_no = delivery.get("关联新发布编号")
            if pub_no:
                publication = self.find_publication(str(pub_no))
            if publication is None:
                for pub in self._rows(PUBLICATION_TABLE):
                    if pub.get("旧投递编号") == delivery.get("投递记录编号"):
                        publication = pub
                        break

            # 重复补登记保持幂等：不新增发布、不重复改变目标当前版本。
            delivery["回执登记时间"] = delivery.get("回执登记时间") or timestamp
            delivery["回执来源"] = source
            delivery["补录窗口"] = "目标写入窗口" if target is not None else ""

            if stale and historical_confirmed:
                # 历史已确认送达：状态、行数和原结论保留，只登记它已不是目标当前版本。
                delivery["status"] = "已送达"
                delivery["回执状态"] = "历史已确认送达，原始投递数据保留"
                delivery["pending"] = False
                delivery["abnormal"] = False
                delivery["是否当前目标版本"] = "否：已有更新轮次，历史回执仍可查证"
                delivery["当前目标生效"] = False
                delivery["可领取"] = False
                delivery["生效状态"] = "historical_receipt_preserved"
                if original_conclusion:
                    delivery["投递结论"] = original_conclusion
                if target is not None:
                    history = target.setdefault("historical_receipts", [])
                    if not any(r.get("receipt_no") == delivery.get("回执编号") for r in history):
                        history.append({
                            "receipt_no": delivery.get("回执编号"),
                            "deliver_no": delivery.get("投递记录编号"),
                            "revision": revision,
                            "superseded_by_revision": current_revision,
                            "registered_at": timestamp,
                            "source": source,
                        })
                if publication is not None:
                    self._append_event(publication, "历史已确认回执保持原投递数据，仅关联到新轮发布")
                message = (
                    f"历史回执 {delivery.get('回执编号')} 保持已送达和原数据；"
                    "不会重复发布，也不会覆盖新轮目标版本"
                )
            elif stale:
                delivery["status"] = "迟到确认（未生效）"
                delivery["回执状态"] = "旧件迟到，已留证但未成为目标当前版本"
                delivery["pending"] = False
                delivery["abnormal"] = True
                delivery["是否当前目标版本"] = "否：已被更高轮次围栏拒绝"
                delivery["当前目标生效"] = False
                delivery["可领取"] = False
                delivery["生效状态"] = "stale_receipt_rejected"
                delivery["投递结论"] = (
                    f"旧件 {delivery.get('投递记录编号')} 的 {delivery.get('投递行数')} 行回执迟到；"
                    "更新轮次已进入目标窗口，本回执只归档为证据，不能覆盖替换件"
                )
                if target is not None:
                    stale_receipts = target.setdefault("stale_receipts", [])
                    if not any(r.get("receipt_no") == delivery.get("回执编号") for r in stale_receipts):
                        stale_receipts.append({
                            "receipt_no": delivery.get("回执编号"),
                            "deliver_no": delivery.get("投递记录编号"),
                            "revision": revision,
                            "rejected_for_revision": current_revision,
                            "registered_at": timestamp,
                            "source": source,
                        })
                if publication is not None:
                    self._append_event(
                        publication,
                        "旧件迟到回执已补录并被目标围栏判定为旧轮证据；未归档成新件发送成功",
                    )
                message = (
                    f"旧回执 {delivery.get('回执编号')} 已补录为迟到证据；"
                    "目标仍只允许更高轮次结果生效"
                )
            else:
                delivery["status"] = "已送达"
                delivery["回执状态"] = "旧件已确认"
                delivery["pending"] = False
                delivery["abnormal"] = False
                delivery["是否当前目标版本"] = "是（当前旧轮版本）"
                delivery["当前目标生效"] = True
                delivery["可领取"] = True
                delivery["生效状态"] = "active_old_revision"
                delivery["投递时间"] = delivery.get("投递时间") or timestamp
                delivery["投递结论"] = f"原次送达 {delivery.get('投递行数')} 行已确认，原始数据保留"
                if target is not None:
                    target["active_revision"] = revision
                    target["active_receipt_no"] = delivery.get("回执编号")
                    target["active_deliver_no"] = delivery.get("投递记录编号")
                    target["active_row_count"] = self._int(delivery.get("投递行数"))
                    target["write_state"] = "旧轮回执已受理"
                    accepted = target.setdefault("accepted_receipts", [])
                    if not any(r.get("receipt_no") == delivery.get("回执编号") for r in accepted):
                        accepted.append({
                            "receipt_no": delivery.get("回执编号"),
                            "deliver_no": delivery.get("投递记录编号"),
                            "revision": revision,
                            "registered_at": timestamp,
                        })
                message = f"原回执 {delivery.get('回执编号')} 已登记，未触发再次发布"

            if already_registered:
                message = f"回执 {delivery.get('回执编号')} 已是登记状态，幂等返回；" + message
            return True, message, delivery

    # 便于不同调用方按业务语言发现同一能力。
    register_receipt = register_old_receipt
    backfill_old_receipt = register_old_receipt
    register_late_receipt = register_old_receipt
    backfill_receipt = register_old_receipt
    confirm_old_receipt = register_old_receipt

    # ------------------------------------------------------------------
    # 目标受理、中断、核对恢复
    # ------------------------------------------------------------------
    def _ack_target(self, pub: dict[str, Any], timestamp: str) -> tuple[bool, str]:
        target_path = str(pub.get("目标位置") or "")
        target = self.find_target(target_path)
        if target is None:
            return False, f"目标窗口 {target_path} 不存在"
        content = target.get("actual_content") or {}
        if content.get("publication_no") != pub.get("发布编号"):
            return False, "目标窗口中的实际内容不属于本次发布，不能确认"
        if self._int(content.get("row_count")) != self._int(pub.get("新件行数")):
            return False, "目标实际写入行数与替换发布不一致，不能受理"

        target["active_revision"] = pub.get("发布修订版本")
        target["active_publication_no"] = pub.get("发布编号")
        target["active_receipt_no"] = pub.get("新回执编号")
        target["active_deliver_no"] = pub.get("新投递编号")
        target["active_row_count"] = pub.get("新件行数")
        target["active_digest"] = pub.get("内容摘要")
        target["accepted_at"] = timestamp
        target["write_state"] = "目标已受理_待本地归档"
        target["status"] = "目标已受理"
        accepted = target.setdefault("accepted_receipts", [])
        if not any(item.get("receipt_no") == pub.get("新回执编号") for item in accepted):
            accepted.append({
                "receipt_no": pub.get("新回执编号"),
                "deliver_no": pub.get("新投递编号"),
                "publication_no": pub.get("发布编号"),
                "revision": pub.get("发布修订版本"),
                "row_count": pub.get("新件行数"),
                "accepted_at": timestamp,
            })

        new_delivery = self.find_delivery(str(pub.get("新投递编号")))
        if new_delivery is not None:
            new_delivery["目标受理"] = True
            new_delivery["目标受理时间"] = timestamp
            new_delivery["目标回执编号"] = pub.get("新回执编号")
            new_delivery["目标受理状态"] = "目标已受理，待确认请求归档"
        return True, "目标已按新轮次回执受理"

    def confirm_publication(
        self,
        pub_ref: str | int,
        *,
        interrupt: bool = False,
        at: str | None = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """确认替换；interrupt=True 模拟目标受理后、响应/归档前断开。"""
        with _LOCK:
            pub = self.find_publication(pub_ref)
            if pub is None:
                return False, f"替换发布 {pub_ref} 不存在", None
            if pub.get("confirmation_state") == "replaced":
                return True, f"替换发布 {pub.get('发布编号')} 已完成，确认请求幂等返回", pub

            timestamp = now_text(at)
            ok, message = self._ack_target(pub, timestamp)
            if not ok:
                return False, message, pub

            pub["目标受理"] = True
            pub["目标受理状态"] = "目标已受理"
            pub["目标受理时间"] = timestamp

            if interrupt:
                pub["status"] = INTERRUPTED_STATE
                pub["confirmation_state"] = "interrupted"
                pub["替换状态"] = "确认中断_目标可能已受理"
                pub["pending"] = True
                pub["abnormal"] = True
                pub["确认请求状态"] = "确认请求断开：目标已受理，本地终态未闭合"
                pub["last_interruption_at"] = timestamp
                self._append_event(pub, "确认请求断开；目标回执已存在，重开页面后应核对并沿同一发布恢复")
                task = self.find_task(pub.get("轮次编号"))
                if task is not None:
                    task["替换确认状态"] = INTERRUPTED_STATE
                    task["目标受理"] = True
                return False, (
                    "确认请求已断开，但目标已实际受理新轮次；"
                    "请重新打开重解析页并核对目标回执后恢复"
                ), pub

            return self.finalize_publication(str(pub.get("发布编号")), at=timestamp)

    def finalize_publication(
        self, pub_ref: str, *, at: str | None = None
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """仅在目标确实受理新轮次后闭合投递、发布和任务状态。"""
        with _LOCK:
            pub = self.find_publication(pub_ref)
            if pub is None:
                return False, f"替换发布 {pub_ref} 不存在", None
            if pub.get("confirmation_state") == "replaced":
                return True, f"替换发布 {pub.get('发布编号')} 已完成，幂等返回", pub

            target = self.find_target(str(pub.get("目标位置") or ""))
            if target is None or target.get("active_publication_no") != pub.get("发布编号"):
                pub["status"] = TARGET_PENDING_STATE
                pub["confirmation_state"] = "target_pending"
                pub["目标受理"] = False
                return False, "目标尚未受理本次替换，任务不能标记为真正完成", pub
            if str(target.get("active_receipt_no")) != str(pub.get("新回执编号")):
                return False, "目标当前回执与本轮发布回执不一致，拒绝闭合", pub

            timestamp = now_text(at)
            new_delivery = self.find_delivery(str(pub.get("新投递编号")))
            if new_delivery is None:
                return False, "结果投递中的替换发布记录缺失，不能完成替换", pub

            row_count = self._int(pub.get("新件行数"))
            new_delivery.update({
                "status": "已送达",
                "pending": False,
                "abnormal": False,
                "投递时间": new_delivery.get("投递时间") or timestamp,
                "已送达行数": str(row_count),
                "缺失行数": "0",
                "可领取": True,
                "当前目标生效": True,
                "是否当前目标版本": "是：目标当前生效轮次",
                "目标受理": True,
                "目标受理状态": "目标已受理并完成归档",
                "目标回执编号": pub.get("新回执编号"),
                "投递结论": (
                    f"替换发布 {pub.get('发布编号')} 已被目标受理，"
                    f"实际写入并确认 {row_count} 行；原次送达 {pub.get('旧投递编号')} 已关联"
                ),
            })

            pub.update({
                "status": REPLACED_STATE,
                "confirmation_state": "replaced",
                "替换状态": "已替换",
                "pending": False,
                "abnormal": False,
                "目标受理": True,
                "目标受理状态": REPLACED_STATE,
                "完成时间": timestamp,
                "有效投递编号": pub.get("新投递编号"),
                "下一次可领取编号": pub.get("新投递编号"),
                "下一次可领取行数": row_count,
                "确认请求状态": "目标回执核对一致，替换完成",
            })
            self._append_event(pub, "目标回执、结果投递和重解析轮次已闭合为同一新轮次")

            old_delivery = self.find_delivery(str(pub.get("旧投递编号")))
            if old_delivery is not None:
                old_delivery["关联有效发布编号"] = pub.get("发布编号")
                old_delivery["关联新轮次"] = pub.get("轮次编号")
                old_delivery["关联新轮回执"] = pub.get("新回执编号")
                old_delivery["证据可打开"] = True
                old_delivery["当前目标生效"] = False
                old_delivery["可领取"] = False
                if old_delivery.get("status") != "迟到确认（未生效）":
                    old_delivery["是否当前目标版本"] = "否：历史原次送达，数据保留"
                else:
                    old_delivery["是否当前目标版本"] = "否：迟到旧轮回执，仅作证据"

            task = self.find_task(pub.get("轮次编号"))
            if task is not None:
                task_pubs = [
                    p for p in self._rows(PUBLICATION_TABLE)
                    if str(p.get("轮次编号")) == str(pub.get("轮次编号"))
                ]
                unfinished = [
                    p for p in task_pubs
                    if p.get("confirmation_state") != "replaced"
                ]
                task["当前发布编号"] = pub.get("发布编号")
                task["发布回执编号"] = pub.get("发布回执编号")
                task["当前有效投递编号"] = pub.get("新投递编号")
                task["下一次可领取编号"] = pub.get("新投递编号")
                task["下一次可领取行数"] = row_count
                task["目标受理"] = True
                if not unfinished:
                    task["status"] = "已完成"
                    task["pending"] = False
                    task["abnormal"] = False
                    task["替换确认状态"] = REPLACED_STATE
                    task["替换状态"] = "已替换"
                    task["重解析结论"] = (
                        f"替换发布 {pub.get('发布编号')} 经目标回执核对完成："
                        f"目标当前认 {pub.get('新投递编号')}（{row_count} 行）；"
                        f"原次送达 {pub.get('旧投递编号')} 与旧回执证据保留可查"
                    )
                else:
                    task["status"] = "执行中"
                    task["替换确认状态"] = TARGET_PENDING_STATE
                    task["替换状态"] = "待核对"

            # 审计留痕，但不把迟到旧回执误记为新件成功。
            audits = self._rows("intake_audit")
            audits.append({
                "id": self._next_id(audits),
                "status": "已核查",
                "pending": False,
                "abnormal": False,
                "审计编号": f"IA-PUB-{pub.get('发布编号')}",
                "关联对象": pub.get("发布回执编号"),
                "操作类型": "替换发布回执闭合",
                "变更前值": f"目标待核对；原次送达 {pub.get('旧投递编号')}",
                "变更后值": f"目标当前版本={pub.get('新投递编号')}，{row_count} 行",
                "操作者标识": "reparse-operator",
                "操作来源": "reparse_task/result_deliver",
                "操作时间": timestamp,
            })
            return True, f"发布 {pub.get('发布编号')} 已真正完成替换", pub

    def reconcile_publication(
        self, pub_ref: str | int, *, at: str | None = None
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """重开页面后的恢复入口：以目标真实受理状态为准。"""
        with _LOCK:
            pub = self.find_publication(pub_ref)
            if pub is None:
                return False, f"替换发布 {pub_ref} 不存在", None
            if pub.get("confirmation_state") == "replaced":
                return True, "该发布已完成，沿同一发布回执打开", pub

            target = self.find_target(str(pub.get("目标位置") or ""))
            if target is None:
                return False, "目标窗口不存在，可使用同一幂等发布重新写入", pub

            if target.get("active_publication_no") == pub.get("发布编号"):
                ok, message, finalized = self.finalize_publication(
                    str(pub.get("发布编号")), at=at
                )
                if ok and finalized is not None:
                    self._append_event(finalized, "重开重解析页后核对到目标受理，已恢复同一轮次")
                return ok, message, finalized

            content = target.get("actual_content") or {}
            if content.get("publication_no") == pub.get("发布编号"):
                pub["status"] = TARGET_PENDING_STATE
                pub["confirmation_state"] = "target_pending"
                pub["目标受理"] = False
                return False, "目标已见到实际写入，但尚无受理回执；仍处于目标尚待核对", pub

            return False, "目标未实际收到本次发布内容；可用同一发布重试，不会新建有效投递", pub

    def resume_publication(
        self, pub_ref: str | int, *, at: str | None = None
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """中断恢复入口：先核对目标；若确认请求未到达，则用同一发布幂等续跑。"""
        with _LOCK:
            pub = self.find_publication(pub_ref)
            if pub is None:
                return False, f"替换发布 {pub_ref} 不存在", None
            if pub.get("confirmation_state") == "replaced":
                return True, "该发布已完成，沿同一发布回执打开", pub

            ok, message, reconciled = self.reconcile_publication(pub_ref, at=at)
            if ok:
                return ok, message, reconciled

            target = self.find_target(str(pub.get("目标位置") or ""))
            new_delivery = self.find_delivery(str(pub.get("新投递编号")))
            if target is not None and new_delivery is not None:
                content = target.get("actual_content") or {}
                if content.get("publication_no") != pub.get("发布编号"):
                    columns = list(new_delivery.get("内容列") or pub.get("内容列") or [])
                    rows = list(new_delivery.get("内容行") or [])
                    if rows:
                        timestamp = now_text(at)
                        target["actual_content"] = {
                            "publication_no": pub.get("发布编号"),
                            "revision": pub.get("发布修订版本"),
                            "deliver_no": pub.get("新投递编号"),
                            "receipt_no": pub.get("新回执编号"),
                            "columns": columns,
                            "rows": rows,
                            "row_count": len(rows),
                            "digest": pub.get("内容摘要"),
                            "rewritten_at": timestamp,
                        }
                        target["actual_row_count"] = len(rows)
                        target["pending_publication_no"] = pub.get("发布编号")
                        target["pending_revision"] = pub.get("发布修订版本")
                        target["write_state"] = "恢复时按原幂等发布补写实际内容"

            # 同一 publication_no / receipt_no 再确认，不创建第二份投递。
            return self.confirm_publication(pub_ref, interrupt=False, at=at)

    def recover_round(
        self, round_ref: str | int, *, at: str | None = None
    ) -> dict[str, Any]:
        """恢复一轮中的所有未闭合发布。"""
        with _LOCK:
            task = self.find_task(round_ref)
            round_no = str(task.get("重解析编号") or round_ref)
            results = []
            for pub in self._rows(PUBLICATION_TABLE):
                if str(pub.get("轮次编号")) != round_no:
                    continue
                if pub.get("confirmation_state") == "replaced":
                    results.append({"publication_no": pub.get("发布编号"), "ok": True, "message": "已完成"})
                    continue
                ok, message, updated = self.resume_publication(pub["发布编号"], at=at)
                results.append({
                    "publication_no": pub.get("发布编号"),
                    "ok": ok,
                    "message": message,
                    "state": (updated or pub).get("confirmation_state"),
                })
            detail = self.round_detail(round_no)
            detail["recovery_results"] = results
            return detail

    # ------------------------------------------------------------------
    # 可领取结果与回执
    # ------------------------------------------------------------------
    def peek_next_claimable_result(
        self, *, target_path: str | None = None, round_no: str | None = None
    ) -> dict[str, Any] | None:
        with _LOCK:
            candidates: list[dict[str, Any]] = []
            for target in self._rows(TARGET_TABLE):
                if target_path and target.get("目标位置") != target_path:
                    continue
                pub_no = target.get("active_publication_no")
                if not pub_no:
                    continue
                pub = self.find_publication(str(pub_no))
                if pub is None:
                    continue
                if round_no and str(pub.get("轮次编号")) != str(round_no):
                    continue
                if pub.get("confirmation_state") != "replaced":
                    continue
                delivery = self.find_delivery(str(pub.get("新投递编号")))
                if delivery is None or delivery.get("status") != "已送达":
                    continue
                if target.get("active_deliver_no") != pub.get("新投递编号"):
                    continue
                candidates.append({
                    "round_no": pub.get("轮次编号"),
                    "publication_no": pub.get("发布编号"),
                    "receipt_no": pub.get("发布回执编号"),
                    "target_receipt_no": pub.get("新回执编号"),
                    "deliver_no": pub.get("新投递编号"),
                    "target_path": pub.get("目标位置"),
                    "row_count": self._int(pub.get("新件行数")),
                    "columns": pub.get("内容列") or delivery.get("内容列") or [],
                    "rows": delivery.get("内容行") or pub.get("内容行") or [],
                    "accepted_at": target.get("accepted_at"),
                    "_sort": self._int(target.get("id")),
                })
            if not candidates:
                return None
            result = sorted(candidates, key=lambda item: item["_sort"])[0]
            result.pop("_sort", None)
            result["claimable"] = True
            result["source_status"] = "目标当前生效且新投递已送达"
            return result

    def claim_next_result(
        self, *, target_path: str | None = None, round_no: str | None = None,
        operator: str = "值班员", at: str | None = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        with _LOCK:
            result = self.peek_next_claimable_result(
                target_path=target_path, round_no=round_no
            )
            if result is None:
                return False, "当前没有经目标回执确认、可实际领取的替换结果", None
            claims = self._rows(CLAIM_TABLE)
            claim = {
                "id": self._next_id(claims),
                "status": "已领取",
                "pending": False,
                "abnormal": False,
                "领取编号": f"RCL-{self._next_id(claims)}",
                "轮次编号": result["round_no"],
                "发布编号": result["publication_no"],
                "回执编号": result["receipt_no"],
                "投递记录编号": result["deliver_no"],
                "目标位置": result["target_path"],
                "领取行数": result["row_count"],
                "operator": operator,
                "claimed_at": now_text(at),
            }
            claims.append(claim)
            result["claim"] = claim
            return True, f"下一次实际可领取结果为 {result['deliver_no']}（{result['row_count']} 行）", result

    def get_receipt(self, receipt_ref: str) -> dict[str, Any] | None:
        with _LOCK:
            ref = str(receipt_ref)
            pub = self.find_publication(ref)
            delivery = self.find_delivery(ref)

            # 旧回执编号可能只落在 result_deliver；反查所属发布。
            if pub is None and delivery is not None:
                pub_ref = delivery.get("关联新发布编号")
                pub = self.find_publication(str(pub_ref)) if pub_ref else None
                if pub is None:
                    for candidate in self._rows(PUBLICATION_TABLE):
                        if candidate.get("旧投递编号") == delivery.get("投递记录编号"):
                            pub = candidate
                            break

            if pub is None and delivery is None:
                return None

            round_no = ""
            if pub is not None:
                round_no = str(pub.get("轮次编号") or "")
                old = self.find_delivery(str(pub.get("旧投递编号")))
                new = self.find_delivery(str(pub.get("新投递编号")))
                target = self.find_target(str(pub.get("目标位置")))
                primary_receipt_no = str(pub.get("发布回执编号") or ref)
                return {
                    "found": True,
                    "receipt_no": ref,
                    "publish_receipt_no": primary_receipt_no,
                    "publication_no": pub.get("发布编号"),
                    "round_no": round_no,
                    "state": pub.get("status"),
                    "confirmation_state": pub.get("confirmation_state"),
                    "target_path": pub.get("目标位置"),
                    "target_accepted": bool(pub.get("目标受理")),
                    "target": target,
                    "old_delivery": old,
                    "new_delivery": new,
                    "associations": {
                        "原次送达": pub.get("旧投递编号"),
                        "原回执": pub.get("旧回执编号"),
                        "新轮投递": pub.get("新投递编号"),
                        "新轮回执": pub.get("新回执编号"),
                    },
                    "next_claimable": self.peek_next_claimable_result(round_no=round_no),
                    "links": {
                        "reparse_task": (
                            f"/reparse_task?round={round_no}"
                            f"&publication={pub.get('发布编号')}"
                            f"&receipt={primary_receipt_no}"
                        ),
                        "result_deliver": f"/result_deliver?receipt={primary_receipt_no}",
                    },
                    "opened_in": ["重解析任务页", "结果投递页"],
                }

            # 普通历史投递回执：没有替换发布也必须能打开。
            round_no = str((delivery or {}).get("轮次编号") or "")
            return {
                "found": True,
                "receipt_no": ref,
                "publication_no": (delivery or {}).get("发布编号", ""),
                "round_no": round_no,
                "state": (delivery or {}).get("status"),
                "target_path": (delivery or {}).get("目标位置"),
                "target_accepted": (delivery or {}).get("status") == "已送达",
                "delivery": delivery,
                "associations": {
                    "原次送达": (delivery or {}).get("投递记录编号"),
                    "原回执": (delivery or {}).get("回执编号", ref),
                    "新轮回执": (delivery or {}).get("新轮回执编号", ""),
                },
                "links": {
                    "reparse_task": f"/reparse_task?round={round_no}&receipt={ref}" if round_no else "/reparse_task",
                    "result_deliver": f"/result_deliver?receipt={ref}",
                },
                "opened_in": ["结果投递页"],
            }

    def verify_consistency(self, round_ref: str | None = None) -> dict[str, Any]:
        with _LOCK:
            errors: list[str] = []
            pubs = self._rows(PUBLICATION_TABLE)
            if round_ref:
                task = self.find_task(round_ref)
                round_no = str(task.get("重解析编号") or round_ref)
                pubs = [p for p in pubs if str(p.get("轮次编号")) == round_no]
            for pub in pubs:
                pub_no = pub.get("发布编号")
                target = self.find_target(str(pub.get("目标位置") or ""))
                new_delivery = self.find_delivery(str(pub.get("新投递编号")))
                if pub.get("confirmation_state") == "replaced":
                    if target is None or target.get("active_publication_no") != pub_no:
                        errors.append(f"{pub_no}: 发布已完成但目标当前版本不一致")
                    if new_delivery is None or new_delivery.get("status") != "已送达":
                        errors.append(f"{pub_no}: 发布已完成但新投递未送达")
                    task = self.find_task(pub.get("轮次编号"))
                    if task is not None and task.get("status") != "已完成":
                        # 同一轮可能还有别的发布未完成；仅当没有其他未完成发布时才是错误。
                        siblings_unfinished = [
                            p for p in pubs
                            if p.get("轮次编号") == pub.get("轮次编号")
                            and p.get("confirmation_state") != "replaced"
                        ]
                        if not siblings_unfinished:
                            errors.append(f"{pub_no}: 目标已替换但重解析任务未完成")
                if int(self._int(pub.get("幂等命中次数"))) < 0:
                    errors.append(f"{pub_no}: 幂等计数异常")

            # 同一目标最多只有一个 active publication。
            for target in self._rows(TARGET_TABLE):
                active = target.get("active_publication_no")
                if active:
                    same = [
                        p for p in pubs
                        if p.get("目标位置") == target.get("目标位置")
                        and p.get("发布编号") == active
                    ]
                    if len(same) != 1:
                        errors.append(f"目标 {target.get('目标位置')} 的生效发布不唯一")
            return {"consistent": not errors, "errors": errors}

    # 这些别名必须放在相关方法定义之后，避免类体前向引用。
    recover_publication = reconcile_publication
    resume_same_publication = resume_publication
    get_next_claimable_result = peek_next_claimable_result
    get_publish_receipt = get_receipt


replacement_publish_service = ReplacementPublishService()
