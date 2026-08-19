"""Ozon 类目模块。

- POST /v1/description-category/tree：拉类目树，取叶子节点
- 上传用 description_category_id + type_id 两个值，externalCategoryId = "desc_id,type_id"
"""
from __future__ import annotations

import json
import os
from typing import Optional

from .client import OzonClient, OzonApiError


class CategoryResolver:
    """把 1688 类目/标题解析为 Ozon description_category_id + type_id。

    解析顺序：
    1. category_mapping.json 缓存（key 为 1688 类目关键词，value 为 externalCategoryId）
    2. 拉类目树按关键词模糊匹配
    """

    def __init__(self, client: OzonClient,
                 mapping_file: Optional[str] = None):
        self.client = client
        self._mapping = self._load_mapping(mapping_file or "config/category_mapping.json")

    @staticmethod
    def _load_mapping(path: str) -> dict:
        """读取 category_mapping.json。文件不存在/损坏则返回空映射，不阻断。"""
        if not os.path.exists(path):
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}

    def _lookup_mapping(self, keywords: list) -> Optional[dict]:
        """在 category_mapping.json 中优先查找。externalCategoryId = 'desc_id,type_id'。

        命中带 _unverified 标记的类目时返回 confidence=MEDIUM 并带 reason，
        交由上层给出明确警告（不静默当作已验证）。
        """
        mappings = self._mapping.get("mappings", [])
        for kw in keywords:
            kw = (kw or "").strip()
            if not kw:
                continue
            for item in mappings:
                if item.get("key") == kw or kw in item.get("keywords", []):
                    ext = item.get("externalCategoryId", "")
                    if "," not in ext:
                        continue
                    desc_id, type_id = ext.split(",", 1)
                    if item.get("_unverified"):
                        return {
                            "description_category_id": desc_id,
                            "type_id": type_id,
                            "category_name": item.get("category_name", kw),
                            "confidence": "MEDIUM",
                            "source": "mapping_cache_unverified",
                            "unverified": True,
                            "reason": item.get("_note",
                                               "类目ID未通过类目树API验证，真实上传前须确认"),
                        }
                    return {
                        "description_category_id": desc_id,
                        "type_id": type_id,
                        "category_name": item.get("category_name", kw),
                        "confidence": "HIGH",
                        "source": "mapping_cache",
                    }
        return None

    def get_tree(self, language: str = "RU"):
        return self.client.request("POST", "/v1/description-category/tree",
                                   {"language": language})

    def find_leaf(self, keywords: list, tree: Optional[list] = None,
                  language: str = "RU") -> dict:
        """在类目树中按关键词模糊定位叶子节点。

        返回: {description_category_id, type_id, category_name, confidence}
        confidence: HIGH(精确命中) / MEDIUM(部分命中) / LOW(兜底)
        """
        # 1. 优先查 category_mapping.json 缓存
        cached = self._lookup_mapping(keywords)
        if cached:
            return cached

        tree = tree or self.get_tree(language).get("result", [])
        # 展平树找叶子
        leaves = self._collect_leaves(tree)

        hits = []
        for leaf in leaves:
            name = leaf.get("category_name", "").lower()
            score = sum(1 for kw in keywords if kw.lower() in name)
            if score > 0:
                hits.append((score, leaf))
        hits.sort(key=lambda x: -x[0])

        if hits:
            _, best = hits[0]
            confidence = "HIGH" if best.get("leaf", True) else "MEDIUM"
            return {
                "description_category_id": best.get("description_category_id"),
                "type_id": best.get("type_id"),
                "category_name": best.get("category_name"),
                "confidence": confidence,
            }

        return self._fallback(keywords)

    def _fallback(self, keywords: list) -> dict:
        return {
            "description_category_id": None,
            "type_id": None,
            "category_name": "未匹配（" + ",".join(keywords[:3]) + "）",
            "confidence": "LOW",
            "reason": (f"关键词 {keywords[:3]} 在 category_mapping.json 与类目树中"
                       "均未匹配到叶子节点，须人工确认类目后再上传"),
        }

    @staticmethod
    def _collect_leaves(nodes: list) -> list:
        leaves = []
        for n in nodes:
            if not n.get("children"):
                leaves.append(n)
            else:
                leaves.extend(CategoryResolver._collect_leaves(n.get("children", [])))
        return leaves

    def scan_title_keywords(self, title: str) -> list:
        """从标题中扫描 category_mapping 里已知的类目关键词（命中长的优先）。

        用于在没有显式 1688 类目时，仍能从标题推断出鞋/拖鞋等已知类目，
        避免仅凭标题前 20 字（可能含营销噪声）匹配失败而静默落入 LOW。
        """
        found = []
        if not title:
            return found
        for item in self._mapping.get("mappings", []):
            keys = [item.get("key")] + list(item.get("keywords", []))
            for k in keys:
                if k and k in title and k not in found:
                    found.append(k)
        # 长关键词优先（如「拖鞋」优先于「鞋」），避免被泛化类目抢先命中
        found.sort(key=len, reverse=True)
        return found

    def build_external_category_id(self, resolved: dict) -> Optional[str]:
        """externalCategoryId = "description_category_id,type_id" 逗号分隔。"""
        if resolved.get("description_category_id") and resolved.get("type_id"):
            return f"{resolved['description_category_id']},{resolved['type_id']}"
        return None
