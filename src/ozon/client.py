"""Ozon API 客户端与认证。

- 认证头：Client-Id + Api-Key
- 支持真实 API（mode=live）与 mock 模式（mode=mock）
- 内置重试与基础错误解析

安全：Client-Id/Api-Key 从 config/settings.json 读取，禁止硬编码进代码。
"""
from __future__ import annotations

import json
import os
import time
from typing import Optional

import requests


def normalize_credentials(cred: dict) -> dict:
    """读取时归一化凭据：修正历史误写入的‘重复 UUID’ Api-Key（不改文件）。

    曾有配置把同一个 36 位 UUID 复制了两次写入 api_key，导致 Ozon 返回
    'Invalid Api-Key'。这里仅做读取时空值/去重，绝不回写凭据文件。
    """
    import re
    cred = dict(cred or {})
    key = cred.get("api_key") or ""
    if len(key) % 2 == 0 and len(key) >= 64:
        half = len(key) // 2
        left, right = key[:half], key[half:]
        if left == right and re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", left):
            cred["api_key"] = left
    return cred


class OzonApiError(Exception):
    """Ozon API 业务/传输错误。"""

    def __init__(self, code: str, message: str, field: str = "",
                 attribute_id: str = "", attribute_name: str = "",
                 suggested_fix: str = "", raw: Optional[dict] = None):
        self.code = code
        self.message = message
        self.field = field
        self.attribute_id = attribute_id
        self.attribute_name = attribute_name
        self.suggested_fix = suggested_fix
        self.raw = raw
        super().__init__(f"[{code}] {message} (field={field} attr={attribute_id}:{attribute_name})")


class MockApiServer:
    """Mock 版 Ozon API：在无真实账号时跑通整条链路，返回与真实一致的响应结构。"""

    def __init__(self, seed_dir: str):
        self.seed_dir = seed_dir
        # 模拟的任务队列：task_id -> {status, items}
        self.tasks: dict = {}

    def _task_done(self, task_id: str) -> dict:
        """模拟一次轮询后任务完成，返回与 /v1/product/import/info 一致的结构。"""
        task = self.tasks.get(task_id, {})
        # 首次查询返回 importing，之后 imported
        state = task.setdefault("_poll_state", 0)
        task["_poll_state"] = state + 1
        if state < 1:
            return {
                "result": {
                    "task_id": task_id,
                    "status": "pending",
                    "items": [
                        {"offer_id": it["offer_id"], "status": "importing",
                         "errors": []} for it in task.get("items", [])
                    ],
                }
            }
        return {
            "result": {
                "task_id": task_id,
                "status": "imported",
                "items": [
                    {"offer_id": it["offer_id"], "status": "imported",
                     "errors": []} for it in task.get("items", [])
                ],
            }
        }

    def handle(self, path: str, payload: dict) -> dict:
        p = payload or {}
        if path == "/v3/product/import":
            import uuid
            task_id = "mock-task-" + uuid.uuid4().hex[:12]
            self.tasks[task_id] = {"items": p.get("items", [])}
            return {"result": {"task_id": task_id}}
        if path == "/v1/product/import/info":
            return self._task_done(p.get("task_id", ""))
        if path == "/v3/product/list":
            items = [{"offer_id": it.get("offer_id"), "product_id": 123456789}
                     for it in p.get("items", [])]
            return {"result": {"items": items, "total": len(items)}}
        if path == "/v3/product/info/list":
            items = []
            for it in p.get("items", []):
                items.append({
                    "offer_id": it.get("offer_id"),
                    "product_id": it.get("product_id"),
                    "status": {"is_created": True, "status": "active",
                               "moderate_status": "approved"},
                    "errors": [],
                })
            return {"result": {"items": items}}
        if path == "/v1/description-category/tree":
            return self._load_seed("category_tree.json")
        if path == "/v1/description-category/attribute":
            return self._load_seed("category_attributes.json")
        if path == "/v1/description-category/attribute/values":
            return self._load_seed("attribute_values.json")
        if path == "/v1/product/import/prices":
            return {"result": {"task_id": "mock-price-task"}}
        if path == "/v2/products/stocks":
            return {"result": {}}
        if path == "/v1/product/pictures/import":
            return {"result": {"result": [{"status": "ok"}]}}
        if path == "/v1/warehouse/list":
            return {"result": [{"warehouse_id": "mock-warehouse-1",
                                "name": "Mock Warehouse"}]}
        return {"result": {}}

    def _load_seed(self, name: str) -> dict:
        path = os.path.join(self.seed_dir, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        return {}


class OzonClient:
    """Ozon Seller API 客户端。"""

    CRED_FILE_HINT = "config/.credentials.json"
    ENV_CLIENT_ID = "OZON_CLIENT_ID"
    ENV_API_KEY = "OZON_API_KEY"
    ENV_WAREHOUSE = "OZON_WAREHOUSE_ID"

    def __init__(self, settings: dict, cred_file: str = ""):
        self.settings = settings
        self.base_url = settings.get("base_url", "https://api-seller.ozon.ru")
        self.mode = settings.get("mode", "mock")
        # 凭据读取优先级：独立凭据文件 > 环境变量 > settings.json
        # 绝不把 Client-Id / Api-Key 写入任何日志/报告。
        self.cred_file = cred_file or os.environ.get("OZON_CRED_FILE", "")
        cred = self._load_credentials()
        self.client_id = cred.get("client_id", "") or os.environ.get(self.ENV_CLIENT_ID, "")
        self.api_key = cred.get("api_key", "") or os.environ.get(self.ENV_API_KEY, "")
        self.timeout = settings.get("timeout_seconds", 30)
        retry = settings.get("retry", {})
        self.max_attempts = retry.get("max_attempts", 3)
        self.backoff = retry.get("backoff_seconds", 2)
        self.session = requests.Session()

        if self.mode == "mock":
            seed_dir = os.path.join(os.path.dirname(__file__), "seed")
            self.mock = MockApiServer(seed_dir)
        else:
            self.mock = None

    # ---- 认证 ----
    def _load_credentials(self) -> dict:
        """从独立凭据文件读取 Client-Id / Api-Key。

        文件路径优先取传入的 cred_file，其次取环境变量 OZON_CRED_FILE，
        再次回退到 skill 内相对路径 config/.credentials.json。
        找不到文件或为空则返回空 dict（不报错，交由 check_auth 判断）。
        """
        if self.mode != "live":
            return {}
        candidates = []
        if self.cred_file:
            candidates.append(self.cred_file)
        else:
            base = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))  # skill 根
            candidates.append(os.path.join("config", ".credentials.json"))
            candidates.append(os.path.join(base, "config", ".credentials.json"))
        for p in candidates:
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        cred = json.load(f) or {}
                    return normalize_credentials(cred)
                except (OSError, json.JSONDecodeError):
                    continue
        return {}

    def _normalized_api_key(self) -> str:
        """返回归一化后的 api_key（兼容历史写入的重复 UUID）。"""
        import re
        key = self.api_key
        if not key:
            return key
        half = len(key) // 2
        if len(key) % 2 == 0 and half >= 32:
            left, right = key[:half], key[half:]
            if left == right and re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", left):
                return left  # 仅读取时改正，绝不回写凭据文件
        return key

    def check_auth(self) -> bool:
        """验证 Client-Id / Api-Key 是否已配置。"""
        ok = bool(self.client_id and self.api_key)
        if not ok:
            print("[认证] 缺少 Client-Id 或 Api-Key。")
            print("        请在 config/.credentials.json 填入，或设置环境变量")
            print("        OZON_CLIENT_ID / OZON_API_KEY，切勿把凭据写进代码或日志。")
        return ok

    # ---- 通用请求 ----
    def __init_log_state(self):
        """初始化请求日志（不含/绝不包含凭据）。"""
        self.request_log = []
        self.last_http_status = None

    def request(self, method: str, path: str, payload: Optional[dict] = None) -> dict:
        if not hasattr(self, "request_log"):
            self.__init_log_state()

        if self.mode == "mock":
            # mock 模式也记录（标记 MOCK），便于对比
            entry = {"mode": "MOCK", "method": method, "endpoint": path}
            self.request_log.append(entry)
            return self.mock.handle(path, payload or {})

        if not self.check_auth():
            raise OzonApiError("AUTH_MISSING", "缺少 Client-Id / Api-Key")

        url = self.base_url + path
        headers = {
            "Client-Id": self.client_id,
            "Api-Key": self._normalized_api_key(),
            "Content-Type": "application/json",
        }

        last_exc = None
        entry = {"mode": "LIVE", "method": method, "endpoint": path,
                 "attempts": 0, "status": None, "task_id": None,
                 "resp_status": None, "error_code": None, "error_message": None}
        for attempt in range(1, self.max_attempts + 1):
            entry["attempts"] = attempt
            try:
                resp = self.session.request(method, url, json=payload,
                                            headers=headers, timeout=self.timeout)
                self.last_http_status = resp.status_code
                entry["resp_status"] = resp.status_code
                data = self._parse(resp, path)
                # 提取 task_id（如存在）；result 可能是 dict 或 list（如类目树），
                # 不能假设一定是 dict。
                _res = data.get("result")
                task_id = _res.get("task_id") if isinstance(_res, dict) else None
                if task_id:
                    entry["task_id"] = task_id
                self.request_log.append(entry)
                return data
            except OzonApiError as e:
                entry["resp_status"] = self.last_http_status
                entry["error_code"] = e.code
                entry["error_message"] = e.message
                self.request_log.append(entry)
                raise
            except requests.RequestException as e:
                last_exc = e
                if attempt < self.max_attempts:
                    time.sleep(self.backoff * attempt)
        self.request_log.append(entry)
        raise OzonApiError("NETWORK_ERROR", f"网络错误: {last_exc}")

    def _parse(self, resp, path: str) -> dict:
        try:
            data = resp.json()
        except ValueError:
            raise OzonApiError("BAD_RESPONSE", f"响应非 JSON，HTTP {resp.status_code}",
                               raw={"status_code": resp.status_code})

        if resp.status_code >= 400:
            raise self._build_error(data, resp.status_code)
        return data

    def _build_error(self, data: dict, status_code: int) -> OzonApiError:
        code = data.get("code", f"HTTP_{status_code}")
        message = data.get("message", "")
        # Ozon 错误结构：{"code": "...", "message": "...", "details": [...]}
        details = data.get("details") or data.get("errors") or []
        if details:
            d = details[0] if isinstance(details, list) else details
            return OzonApiError(
                code=str(d.get("code", code)),
                message=str(d.get("message", message)),
                field=str(d.get("field", "")),
                attribute_id=str(d.get("attribute_id", "")),
                attribute_name=str(d.get("attribute_name", "")),
                raw=data,
            )
        return OzonApiError(code, message, raw=data)
