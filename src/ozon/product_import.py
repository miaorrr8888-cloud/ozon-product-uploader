"""Ozon 商品导入与任务查询。

- POST /v3/product/import：创建/更新商品，返回 task_id
- POST /v1/product/import/info：轮询任务状态（task_id）
"""
from __future__ import annotations

import time
from typing import Optional

from .client import OzonClient, OzonApiError


class ProductImporter:
    """商品导入 + 异步任务轮询。"""

    def __init__(self, client: OzonClient):
        self.client = client

    def import_products(self, items: list) -> str:
        """POST /v3/product/import，返回 task_id。

        items: list[dict]，每个元素是一个商品/变体（offer_id 唯一）。
        """
        resp = self.client.request("POST", "/v3/product/import",
                                   {"items": items})
        task_id = resp.get("result", {}).get("task_id")
        if not task_id:
            raise OzonApiError("NO_TASK_ID", "import 响应缺少 task_id", raw=resp)
        return task_id

    def get_import_info(self, task_id: str) -> dict:
        """POST /v1/product/import/info，返回任务详情。"""
        return self.client.request("POST", "/v1/product/import/info",
                                   {"task_id": task_id})

    def poll_until_done(self, task_id: str,
                        interval: int = 5, max_polls: int = 60) -> dict:
        """轮询任务直到终态（imported/failed）或超时。"""
        for _ in range(max_polls):
            info = self.get_import_info(task_id)
            items = info.get("result", {}).get("items", [])
            statuses = {it.get("status") for it in items}
            # 终态：全部 imported 或存在 failed
            if statuses and statuses.issubset({"imported", "failed"}):
                return info
            time.sleep(interval)
        raise OzonApiError("TASK_TIMEOUT", f"任务 {task_id} 轮询超时")
