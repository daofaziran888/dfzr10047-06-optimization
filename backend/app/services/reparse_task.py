"""重解析任务领域服务：按位点择定覆盖策略并编排历史批次重解析流程，产出重解析单数据集。"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.services.base import BaseModuleService
from app.services.replacement_publish import replacement_publish_service
from app.store import store


class ReparseTaskService(BaseModuleService):
    MODULE = "reparse_task"
    ENTITY = "重解析单"
    OPERATION_TERM = "回填"
    LIST_FIELDS = ["重解析编号", "关联批次", "重解析原因", "覆盖策略", "起始位点", "截止位点", "受影响投递数", "重解析结论"]
    REQUIRED_FIELDS = ["重解析编号", "关联批次", "重解析原因"]
    STATUS_ORDER = ["待执行", "执行中", "已完成", "被中止"]
    ACTION_RULES = {"启动重解析": "执行中", "确认完成": "已完成", "中止任务": "被中止"}
    NEGATIVE_ACTIONS = ["中止任务"]

    KEEP_OLD = "旧投递保留"
    REPLACE_OLD = "被新记录替代"
    STRATEGIES = (KEEP_OLD, REPLACE_OLD)

    def _find(self, task_no: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("重解析编号") == task_no:
                return row
        return None

    # ------------------------------------------------------------------
    # 替换发布一致性门面：页面和通用动作都从这里进入同一协调器。
    # ------------------------------------------------------------------
    def replacement_console(self, **kwargs: Any) -> dict[str, Any]:
        return replacement_publish_service.console(**kwargs)

    def ensure_replace_demo(self) -> dict[str, Any]:
        return replacement_publish_service.ensure_demo_scenario()

    def publish_replacement(self, round_ref: str | int, **kwargs: Any):
        return replacement_publish_service.submit_replacement(round_ref, **kwargs)

    submit_replace = publish_replacement
    create_replace_publication = publish_replacement

    def confirm_replacement(self, publication_ref: str | int, **kwargs: Any):
        return replacement_publish_service.confirm_publication(publication_ref, **kwargs)

    confirm_replace = confirm_replacement

    def register_old_receipt(self, receipt_ref: str | None = None, **kwargs: Any):
        return replacement_publish_service.register_old_receipt(receipt_ref, **kwargs)

    register_late_receipt = register_old_receipt
    backfill_old_receipt = register_old_receipt

    def reconcile_replacement(self, publication_ref: str | int, **kwargs: Any):
        return replacement_publish_service.reconcile_publication(publication_ref, **kwargs)

    def resume_replacement(self, publication_ref: str | int, **kwargs: Any):
        return replacement_publish_service.resume_publication(publication_ref, **kwargs)

    recover_publication = resume_replacement

    def recover_round(self, round_ref: str | int, **kwargs: Any) -> dict[str, Any]:
        return replacement_publish_service.recover_round(round_ref, **kwargs)

    def publish_receipt(self, receipt_ref: str) -> dict[str, Any] | None:
        return replacement_publish_service.get_receipt(receipt_ref)

    get_publish_receipt = publish_receipt

    def next_claimable_result(self, **kwargs: Any) -> dict[str, Any] | None:
        return replacement_publish_service.peek_next_claimable_result(**kwargs)

    get_next_claimable_result = next_claimable_result

    def claim_next_result(self, **kwargs: Any):
        return replacement_publish_service.claim_next_result(**kwargs)

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """把通用资源动作接入真实领域流转，避免前端只改状态字段。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        task_no = str(entry.get("重解析编号") or "")
        values = dict(getattr(payload, "values", None) or {}) if payload is not None else {}
        remark = getattr(payload, "remark", None) if payload is not None else None

        if action == "启动重解析":
            ok, message = self.start_task(task_no)
            return (entry if ok else None), message
        if action == "中止任务":
            reason = str(values.get("reason") or values.get("中止原因") or remark or "值班员中止")
            ok, message = self.abort_task(task_no, reason)
            return (entry if ok else None), message
        if action in {"确认替换", "确认完成"}:
            # “确认替换”走发布/目标回执状态机；“确认完成”保留旧的一次性完成兼容入口。
            pub_ref = values.get("publication_no") or entry.get("当前发布编号")
            if action == "确认替换" and not pub_ref:
                ok, message, publication = replacement_publish_service.submit_replacement(
                    task_no,
                    publication_no=values.get("publication_no"),
                    idempotency_key=getattr(payload, "idempotency_key", None),
                    candidate_no=values.get("candidate_no"),
                    old_deliver_no=values.get("old_deliver_no"),
                )
                if not ok:
                    return None, message
                return entry, message
            if pub_ref:
                interrupt = bool(values.get("interrupt") or getattr(payload, "interrupt", False))
                ok, message, pub = replacement_publish_service.confirm_publication(
                    str(pub_ref), interrupt=interrupt
                )
                # 通用动作路由以“entry 是否为 None”判定 ok；失败时不能回传对象，
                # 否则中断会被误报为成功。完整发布状态由 console/receipt 接口回查。
                return (entry if ok else None), message
            count = self._to_int(values.get("受影响投递数") or entry.get("受影响投递数"), 1)
            conclusion = str(
                values.get("重解析结论")
                or values.get("conclusion")
                or remark
                or "重解析完成"
            )
            ok, message, done = self.complete_task(task_no, count, conclusion)
            return (done if ok else None), message

        return super().run_action(entry_id, action)

    @staticmethod
    def _to_int(value: Any, default: int = 0) -> int:
        try:
            return int(str(value))
        except (TypeError, ValueError):
            return default

    def plan_position_range(self, task_no: str, reason: str,
                            coverage_strategy: str, affected_batches: list[str],
                            batch_positions: dict[str, str]) -> tuple[bool, str, dict[str, Any] | None]:
        """按位点规划重解析范围：位点取受影响批次的最小/最大值。

        覆盖策略必须是已批准枚举；受影响批次为空时不建单。
        """
        if coverage_strategy not in self.STRATEGIES:
            return False, (
                f"覆盖策略「{coverage_strategy}」不在允许范围 {list(self.STRATEGIES)}"
            ), None
        if not affected_batches:
            return False, "受影响批次为空，无需创建重解析单", None

        positioned = {b: batch_positions[b] for b in affected_batches if b in batch_positions}
        if not positioned:
            return False, (
                f"受影响批次 {affected_batches[:5]} 均无位点信息，无法确定重解析范围"
            ), None

        ordered = sorted(positioned.items(), key=lambda kv: kv[1])
        start_position = ordered[0][1]
        end_position = ordered[-1][1]
        if start_position > end_position:
            return False, f"起始位点 {start_position} 晚于截止位点 {end_position}", None

        rows = store.rows(self.MODULE)
        if any(r.get("重解析编号") == task_no for r in rows):
            return False, f"重解析单 {task_no} 已存在，不得重复创建", None

        entry_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        entry = {
            "id": entry_id, "status": "待执行", "pending": True, "abnormal": False,
            "重解析编号": task_no,
            "关联批次": ordered[0][0],
            "重解析原因": reason,
            "覆盖策略": coverage_strategy,
            "起始位点": start_position,
            "截止位点": end_position,
            "受影响投递数": str(len(ordered)),
            "受影响批次": ",".join(b for b, _ in ordered),
            "重解析结论": "",
        }
        rows.append(entry)
        return True, (
            f"重解析单 {task_no} 已建单：范围 [{start_position}, {end_position}] "
            f"覆盖 {len(ordered)} 个批次，覆盖策略「{coverage_strategy}」"
        ), dict(entry)

    def batches_in_range(self, start_position: str, end_position: str) -> list[str]:
        """列出位点区间内的投递批次，供重解析执行范围核对。"""
        matched: list[str] = []
        for row in store.rows("file_intake"):
            batch_no = str(row.get("批次编号") or "")
            deliver_time = str(row.get("投递时间") or "")
            if not deliver_time:
                continue
            if start_position <= deliver_time <= end_position:
                matched.append(batch_no)
        return sorted(matched)

    def start_task(self, task_no: str) -> tuple[bool, str]:
        """启动重解析：已完成/已中止的单不得重新执行。"""
        task = self._find(task_no)
        if task is None:
            return False, f"重解析单 {task_no} 不存在"
        if task.get("status") == "已完成":
            return False, f"重解析单 {task_no} 已完成，不能重新启动"
        if task.get("status") == "被中止":
            return False, f"重解析单 {task_no} 已被中止，不能重新启动"
        task["status"] = "执行中"
        task["pending"] = True
        task["abnormal"] = False
        return True, f"重解析单 {task_no} 已开始执行"

    def complete_task(self, task_no: str, reparsed_count: int,
                      conclusion: str) -> tuple[bool, str, dict[str, Any] | None]:
        """确认完成：按覆盖策略处置旧投递记录，两种策略数据终态不同。"""
        task = self._find(task_no)
        if task is None:
            return False, f"重解析单 {task_no} 不存在", None
        if task.get("status") == "已完成":
            return False, f"重解析单 {task_no} 已完成，不能重复确认", dict(task)
        if task.get("status") == "被中止":
            return False, f"重解析单 {task_no} 已被中止，不能确认完成", dict(task)

        strategy = str(task.get("覆盖策略") or "")
        affected = [
            b.strip() for b in str(task.get("受影响批次") or "").split(",") if b.strip()
        ]
        handled = self._apply_coverage_strategy(strategy, affected, task_no)

        task["status"] = "已完成"
        task["pending"] = False
        task["abnormal"] = False
        task["受影响投递数"] = str(reparsed_count)
        task["重解析结论"] = f"{conclusion}；{handled}"
        return True, (
            f"重解析单 {task_no} 已完成，重解析 {reparsed_count} 个批次，{handled}"
        ), dict(task)

    def _deliveries_of_batch(self, intake_batch: str) -> list[dict[str, Any]]:
        """沿真实引用链找出投递批次对应的全部投递记录。

        链路：投递批次 → 解析批次(关联投递批次) → 输出契约(关联批次=批次记录编号)
              → 投递记录(关联契约)。
        """
        batch_nos = {
            str(b.get("批次记录编号")) for b in store.rows("parse_batch")
            if str(b.get("关联投递批次")) == intake_batch
        }
        contract_nos = {
            str(c.get("契约编号")) for c in store.rows("output_contract")
            if str(c.get("关联批次")) in batch_nos
        }
        return [
            d for d in store.rows("result_deliver")
            if str(d.get("关联契约")) in contract_nos
        ]

    def affected_deliveries(self, intake_batch: str) -> list[str]:
        """输出重解析会影响到的投递记录编号，供受影响投递数核对。"""
        return [str(d.get("投递记录编号")) for d in self._deliveries_of_batch(intake_batch)]

    def _apply_coverage_strategy(self, strategy: str, affected: list[str],
                                 task_no: str) -> str:
        """执行覆盖策略对旧投递记录的处置。

        旧投递保留：旧记录状态不变，仅追加归档标记，下游可同时看到新旧两版。
        被新记录替代：旧记录标记为已作废，下游只看到新版投递。
        """
        touched = 0
        for batch_no in affected:
            for record in self._deliveries_of_batch(batch_no):
                touched += 1
                if strategy == self.KEEP_OLD:
                    record["归档标记"] = f"由 {task_no} 重解析产生新版本，旧投递保留可查"
                    record["新版本任务"] = task_no
                elif strategy == self.REPLACE_OLD:
                    # 状态可裁决为作废，但历史回执的原始字段/结论必须留证。
                    record.setdefault("原始投递快照", deepcopy(record))
                    record["status"] = "已作废"
                    record["pending"] = False
                    record["abnormal"] = True
                    record["投递结论"] = (
                        f"被 {task_no} 重解析结果替代，旧投递记录作废"
                    )
                    record["替代任务"] = task_no
        if strategy == self.KEEP_OLD:
            return f"旧投递保留：{touched} 条投递记录追加归档标记，新旧版本并存"
        if strategy == self.REPLACE_OLD:
            return f"被新记录替代：{touched} 条旧投递记录已作废，下游只读新版本"
        return "未识别的覆盖策略，未处置旧投递记录"

    def abort_task(self, task_no: str, reason: str) -> tuple[bool, str]:
        """中止任务：已完成的单不能中止，旧投递记录保持原状。"""
        task = self._find(task_no)
        if task is None:
            return False, f"重解析单 {task_no} 不存在"
        if task.get("status") == "已完成":
            return False, f"重解析单 {task_no} 已完成，不能中止"
        if task.get("status") == "被中止":
            return False, f"重解析单 {task_no} 已处于中止状态"
        task["status"] = "被中止"
        task["pending"] = False
        task["abnormal"] = True
        task["重解析结论"] = f"中止：{reason}"
        return True, f"重解析单 {task_no} 已中止：{reason}"

    def pending_tasks(self) -> list[dict[str, Any]]:
        """列出待执行/执行中的重解析单，供调度看板消费。"""
        return [
            {
                "重解析编号": r.get("重解析编号"),
                "关联批次": r.get("关联批次"),
                "覆盖策略": r.get("覆盖策略"),
                "起始位点": r.get("起始位点"),
                "截止位点": r.get("截止位点"),
                "status": r.get("status"),
            }
            for r in store.rows(self.MODULE)
            if r.get("status") in ("待执行", "执行中")
        ]
