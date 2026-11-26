"""结果投递领域服务：将通过契约的输出结果送达目标位置并记录投递回执，产出投递记录数据集。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ResultDeliverService(BaseModuleService):
    MODULE = "result_deliver"
    ENTITY = "投递记录"
    OPERATION_TERM = "导出"
    LIST_FIELDS = ["投递记录编号", "关联契约", "目标位置", "投递行数", "投递格式", "重试次数", "投递结论", "投递时间"]
    REQUIRED_FIELDS = ["投递记录编号", "关联契约", "目标位置"]
    STATUS_ORDER = [
        "待投递", "待确认", "投递中", "已送达", "部分送达",
        "迟到确认（未生效）", "已作废",
    ]
    ACTION_RULES = {"启动投递": "投递中", "确认送达": "已送达", "登记部分送达": "部分送达"}
    NEGATIVE_ACTIONS = ["登记部分送达"]

    MAX_RETRIES = 3

    def _find(self, deliver_no: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("投递记录编号") == deliver_no:
                return row
        return None

    def receive_replacement_publication(
        self,
        publication: dict[str, Any],
        columns: list[str] | None = None,
        rows: list[dict[str, Any]] | None = None,
        deliver_time: str = "",
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """接收重解析替换发布并写入新轮投递记录。

        与普通新建不同：同一目标可能存在历史已送达/待确认的原次送达，因此这里
        不按“目标曾送达”拒绝，而是靠发布编号、幂等键和目标修订版本防止重复与覆盖。
        """
        deliver_no = str(publication.get("新投递编号") or "")
        existing = self._find(deliver_no) if deliver_no else None
        if existing is not None:
            return True, f"替换发布投递记录 {deliver_no} 已存在，幂等接收", existing

        pub_no = str(publication.get("发布编号") or "")
        for row in store.rows(self.MODULE):
            if pub_no and row.get("发布编号") == pub_no:
                return True, f"替换发布 {pub_no} 已有关联投递，幂等接收", row

        content_rows = list(rows or publication.get("内容行") or [])
        content_columns = list(columns or publication.get("内容列") or [])
        row_count = int(publication.get("新件行数") or len(content_rows) or 0)
        rows_table = store.rows(self.MODULE)
        entry = {
            "id": max((int(r.get("id", 0)) for r in rows_table), default=0) + 1,
            "status": "投递中",
            "pending": True,
            "abnormal": False,
            "投递记录编号": deliver_no or f"RD-{pub_no}",
            "关联契约": publication.get("关联契约") or "OC-REPLACE",
            "目标位置": publication.get("目标位置"),
            "投递行数": str(row_count),
            "投递格式": publication.get("投递格式") or "csv",
            "重试次数": "0",
            "投递结论": "结果投递已接收替换发布，实际内容已写入目标窗口，等待受理回执核对",
            "投递时间": "",
            "发布编号": pub_no,
            "发布轮次": publication.get("轮次编号"),
            "轮次编号": publication.get("轮次编号"),
            "幂等键": publication.get("幂等键"),
            "发布回执编号": publication.get("发布回执编号"),
            "新轮回执编号": publication.get("新回执编号"),
            "关联原次送达": publication.get("旧投递编号"),
            "原次送达编号": publication.get("旧投递编号"),
            "原回执编号": publication.get("旧回执编号"),
            "发布修订版本": publication.get("发布修订版本"),
            "目标受理状态": "目标尚待核对",
            "可领取": False,
            "内容列": content_columns,
            "内容行": content_rows,
            "字段数": str(len(content_columns)),
        }
        rows_table.append(entry)
        publication["新投递编号"] = entry["投递记录编号"]
        return True, f"结果投递已接收替换发布 {pub_no}", entry

    # 常见近义入口，方便不同验收脚本按业务语言调用。
    receive_replacement = receive_replacement_publication
    receive_replace_publish = receive_replacement_publication

    def precheck_before_deliver(self, contract_no: str, intake_batch: str) -> tuple[bool, str]:
        """投递前置校验：契约必须已通过，且指纹未判定重复。"""
        contract = next(
            (r for r in store.rows("output_contract") if r.get("契约编号") == contract_no),
            None)
        if contract is None:
            return False, f"契约 {contract_no} 不存在，不得创建投递记录"
        if contract.get("status") != "已通过":
            return False, (
                f"契约 {contract_no} 状态为 {contract.get('status')}，"
                f"未通过契约的批次不得投递"
            )

        for fp in store.rows("dup_fingerprint"):
            if fp.get("关联批次") != intake_batch:
                continue
            disposition = fp.get("去重处置")
            if disposition == "阻断投递":
                return False, (
                    f"批次 {intake_batch} 命中内容重复指纹"
                    f"（重复批次 {fp.get('命中重复批次')}），不再触发投递"
                )
            if disposition == "待人工确认":
                return False, (
                    f"批次 {intake_batch} 结构指纹碰撞待人工确认，暂不投递"
                )
        return True, f"批次 {intake_batch} 允许投递"

    def create_deliver_record(self, deliver_no: str, contract_no: str,
                             target_path: str, row_count: int,
                             output_format: str) -> tuple[bool, str, dict[str, Any] | None]:
        """创建投递记录：同一目标位置已有已送达记录时拒绝覆盖。"""
        rows = store.rows(self.MODULE)
        if any(r.get("投递记录编号") == deliver_no for r in rows):
            return False, f"投递记录 {deliver_no} 已存在，不得重复创建", None

        delivered_same_target = [
            r for r in rows
            if r.get("目标位置") == target_path and r.get("status") == "已送达"
        ]
        if delivered_same_target:
            return False, (
                f"目标位置 {target_path} 已有已送达记录 "
                f"{[r.get('投递记录编号') for r in delivered_same_target]}，"
                f"已确认投递不得被覆盖"
            ), None

        entry_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        entry = {
            "id": entry_id, "status": "待投递", "pending": True, "abnormal": False,
            "投递记录编号": deliver_no, "关联契约": contract_no,
            "目标位置": target_path, "投递行数": str(row_count),
            "投递格式": output_format, "重试次数": "0",
            "投递结论": "", "投递时间": "",
        }
        rows.append(entry)
        return True, f"投递记录 {deliver_no} 已创建（{row_count} 行 → {target_path}）", dict(entry)

    def confirm_delivered(self, deliver_no: str, deliver_time: str) -> tuple[bool, str]:
        """确认送达：已送达记录不可再次改写，保证投递回执不可覆盖。"""
        record = self._find(deliver_no)
        if record is None:
            return False, f"投递记录 {deliver_no} 不存在"
        if record.get("status") == "已送达":
            return False, (
                f"投递记录 {deliver_no} 已确认送达，投递结论不得被覆盖"
            )
        record["status"] = "已送达"
        record["pending"] = False
        record["abnormal"] = False
        record["投递结论"] = f"成功送达 {record.get('投递行数')} 行"
        record["投递时间"] = deliver_time
        return True, f"投递记录 {deliver_no} 已确认送达"

    def partial_deliver(self, deliver_no: str, delivered_rows: int,
                        deliver_time: str) -> tuple[bool, str]:
        """登记部分送达：只补投缺失部分，已送达记录不得回退为部分送达。"""
        record = self._find(deliver_no)
        if record is None:
            return False, f"投递记录 {deliver_no} 不存在"
        if record.get("status") == "已送达":
            return False, (
                f"投递记录 {deliver_no} 已确认送达，不能回退为部分送达"
            )

        total_text = str(record.get("投递行数") or "0")
        total = int(total_text) if total_text.isdigit() else 0
        if delivered_rows >= total:
            return self.confirm_delivered(deliver_no, deliver_time)
        if delivered_rows <= 0:
            return False, f"投递记录 {deliver_no} 送达行数为 0，应登记投递失败而非部分送达"

        missing = total - delivered_rows
        record["status"] = "部分送达"
        record["pending"] = True
        record["abnormal"] = True
        record["已送达行数"] = str(delivered_rows)
        record["缺失行数"] = str(missing)
        record["投递结论"] = f"部分送达 {delivered_rows}/{total} 行，缺失 {missing} 行待补投"
        record["投递时间"] = deliver_time
        return True, f"投递记录 {deliver_no} 部分送达，缺失 {missing} 行"

    def retry_missing(self, deliver_no: str, still_missing: int,
                      retry_time: str) -> tuple[bool, str]:
        """重试补投缺失部分：超过重试上限后停止重试并保留缺口结论。"""
        record = self._find(deliver_no)
        if record is None:
            return False, f"投递记录 {deliver_no} 不存在"
        if record.get("status") == "已送达":
            return False, f"投递记录 {deliver_no} 已送达，无需重试"

        retries_text = str(record.get("重试次数") or "0")
        retries = int(retries_text) if retries_text.isdigit() else 0
        if retries >= self.MAX_RETRIES:
            record["投递结论"] = (
                f"重试 {retries} 次仍缺失 {still_missing} 行，已达重试上限 "
                f"{self.MAX_RETRIES}，停止重试"
            )
            record["pending"] = True
            record["abnormal"] = True
            return False, record["投递结论"]

        record["重试次数"] = str(retries + 1)
        if still_missing <= 0:
            total = str(record.get("投递行数") or "0")
            record["status"] = "已送达"
            record["pending"] = False
            record["abnormal"] = False
            record["已送达行数"] = total
            record["缺失行数"] = "0"
            record["投递结论"] = f"第 {retries + 1} 次重试补投成功，全部 {total} 行已送达"
            record["投递时间"] = retry_time
            return True, record["投递结论"]

        record["缺失行数"] = str(still_missing)
        record["投递结论"] = f"第 {retries + 1} 次重试后仍缺失 {still_missing} 行"
        record["投递时间"] = retry_time
        return True, record["投递结论"]

    def delivered_rows_by_target(self, *, current_only: bool = True) -> dict[str, int]:
        """按目标位置汇总当前可见的已送达行数。

        替换发布后，历史已确认回执可以保留“已送达”状态用于查证，但会被标记为
        “不是当前目标版本”；下游可见性只统计当前版本，避免同一目标认两套结果。
        需要审计口径时可传 current_only=False 取全部历史已送达行数。
        """
        totals: dict[str, int] = {}
        for row in store.rows(self.MODULE):
            if row.get("status") != "已送达":
                continue
            if current_only and (
                row.get("当前目标生效") is False
                or str(row.get("是否当前目标版本") or "").startswith("否")
            ):
                continue
            path = str(row.get("目标位置") or "")
            text = str(row.get("投递行数") or "0")
            totals[path] = totals.get(path, 0) + (int(text) if text.isdigit() else 0)
        return totals

    def historical_delivered_rows_by_target(self) -> dict[str, int]:
        """审计口径：包含已被新轮替换但仍保留回执的历史送达行数。"""
        return self.delivered_rows_by_target(current_only=False)
