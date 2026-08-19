"""Ozon 商品状态与错误解析模块。

- POST /v3/product/list：拿 offer_id + product_id
- POST /v3/product/info/list：查询商品详情/状态/错误
- 错误解析：code / message / field / attribute_id / attribute_name
"""
from __future__ import annotations

from .client import OzonClient


class ProductStatus:
    """商品状态查询与错误解析。"""

    def __init__(self, client: OzonClient):
        self.client = client

    def list_products(self, items: list = None, limit: int = 100) -> dict:
        """POST /v3/product/list，返回 offer_id + product_id 对。

        Ozon 要求 filter 字段必须存在（空对象也可），缺省会 400 报
        "invalid GetProductListRequest.Filter: value is required"。
        """
        payload = {"limit": limit, "filter": {}}
        if items:
            payload["filter"]["offer_id"] = items
        return self.client.request("POST", "/v3/product/list", payload)

    def info_list(self, items: list) -> dict:
        """POST /v3/product/info/list，items=[{offer_id} 或 {product_id}]。"""
        return self.client.request("POST", "/v3/product/info/list",
                                   {"items": items})

    def parse_errors(self, item: dict) -> list:
        """把单商品的 errors[] 解析成结构化错误。"""
        out = []
        for e in item.get("errors", []) or []:
            texts = e.get("texts", {}) or {}
            out.append({
                "code": e.get("code"),
                "message": texts.get("message") or e.get("message"),
                "field": e.get("field"),
                "attribute_id": e.get("attribute_id"),
                "attribute_name": texts.get("attribute_name"),
                "description": texts.get("description"),
            })
        return out

    def status_summary(self, item: dict) -> dict:
        """提取商品状态摘要。"""
        st = item.get("status", {}) or {}
        return {
            "is_created": st.get("is_created"),
            "status": st.get("status"),
            "moderate_status": st.get("moderate_status"),
            "status_name": st.get("status_name"),
            "validation_status": st.get("validation_status"),
        }
