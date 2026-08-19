"""Ozon 属性字典值模块。

- POST /v1/description-category/attribute/values：查字典属性可选值
- 返回 dictionary_value_id + value（俄语文本）
- 字典属性必须查字典拿 dictionary_value_id，禁止手写/猜值
"""
from __future__ import annotations

from .client import OzonClient


class DictionaryResolver:
    """为字典属性查询可选值，并匹配目标值。"""

    def __init__(self, client: OzonClient):
        self.client = client

    def get_values(self, attribute_id: int, description_category_id: int,
                   type_id: int, language: str = "RU", limit: int = 200,
                   last_value_id: int = 0) -> list:
        resp = self.client.request(
            "POST", "/v1/description-category/attribute/values",
            {"attribute_id": attribute_id,
             "description_category_id": description_category_id,
             "type_id": type_id, "language": language,
             "limit": limit, "last_value_id": last_value_id})
        return resp.get("result", [])

    def find_value(self, attribute_id: int, description_category_id: int,
                   type_id: int, target: str, language: str = "RU",
                   last_value_id: int = 0) -> dict:
        """在字典中查找与 target（中文/英文）匹配的可选值。

        返回: {dictionary_value_id, value} 或 {} (未找到，进 NEEDS_REVIEW)
        """
        target = (target or "").strip().lower()
        if not target:
            return {}
        values = self.get_values(attribute_id, description_category_id,
                                 type_id, language, last_value_id)
        for v in values:
            if str(v.get("value", "")).lower() == target:
                return {"dictionary_value_id": v.get("id"),
                        "value": v.get("value")}
        return {}
