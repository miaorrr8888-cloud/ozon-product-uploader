"""Ozon 属性模块。

- POST /v1/description-category/attribute：按类目拉属性
- 关键字段：attribute_id / is_required / is_collection / dictionary_id
- dictionary_id>0 表示该属性值需查字典（禁止手写/猜值）
"""
from __future__ import annotations

from .client import OzonClient


class AttributeManager:
    """拉取类目属性，并生成 Ozon attributes[] 结构。"""

    def __init__(self, client: OzonClient):
        self.client = client

    def get_attributes(self, description_category_id: int, type_id: int,
                       language: str = "RU") -> list:
        resp = self.client.request(
            "POST", "/v1/description-category/attribute",
            {"description_category_id": description_category_id,
             "type_id": type_id, "language": language})
        return resp.get("result", [])

    def required_ids(self, attributes: list) -> list:
        return [a.get("id") for a in attributes if a.get("is_required")]

    def is_dictionary(self, attribute: dict) -> bool:
        return int(attribute.get("dictionary_id", 0)) > 0

    def build_attribute(self, attribute_id: int, value: str,
                        dictionary_value_id: int = 0) -> dict:
        """构造 attributes[] 中的单个元素。

        - 字典属性(dictionary_id>0)：需带 dictionary_value_id，value 填字典值文本
        - 自由属性：仅 value 文本
        """
        values = []
        if dictionary_value_id:
            values.append({"dictionary_value_id": dictionary_value_id,
                           "value": value})
        else:
            values.append({"value": value})
        return {"id": attribute_id, "values": values}
