"""中文 → 俄语商品本地化 + Ozon 标题生成。

MVP 原则：
- 不做营销性虚构；中文无品牌则不造品牌。
- 标题 = 类目词 + 核心属性（如实翻译），去掉 1688 供应商营销词/内部货号。
- 俄语翻译：MVP 用配置化的 词表 (term_map) 做基础映射，缺失词标记 NEEDS_REVIEW，
  不硬编造译文。真实翻译建议接第三方翻译 API（第二阶段）。
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional


# 1688 供应商营销词/内部货号噪声，标题中剔除
_NOISE_PATTERNS = [
    r"厂家直销", r"现货", r"批发", r"包邮", r"热销", r"爆款", r"一件代发",
    r"抖音同款", r"网红", r"ins同款", r"特价", r"促销", r"清仓",
    r"\b[0-9]{6,}\b",        # 长数字内部货号
]


class ProductLocalizer:
    """标题/描述本地化：中文噪声清理 + 词表俄译。"""

    def __init__(self, term_map_path: Optional[str] = None):
        self.term_map: dict = {}
        if term_map_path and os.path.exists(term_map_path):
            with open(term_map_path, encoding="utf-8") as f:
                self.term_map = json.load(f)

    def clean_title(self, raw_title: str) -> str:
        t = raw_title
        for p in _NOISE_PATTERNS:
            t = re.sub(p, "", t)
        t = re.sub(r"\s+", " ", t).strip(" -—|,，")
        return t

    def to_russian(self, text: str) -> str:
        """按词表把中文短语映射为俄语；未命中词保留原文并标记。"""
        # 整体精确命中
        if text in self.term_map:
            return self.term_map[text]
        # 逐词映射
        words = re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+", text)
        parts = []
        missing = []
        for w in words:
            if w in self.term_map:
                parts.append(self.term_map[w])
            else:
                parts.append(w)
                missing.append(w)
        result = " ".join(parts).strip()
        if missing:
            print(f"[本地化] 未命中词（保留原文，需人工复核）: {missing}")
        return result

    def build_ozon_title(self, category_ru: str, core_attrs: list, brand: str = "") -> str:
        """Ozon 标题 = 类目俄语 + 核心属性词 + 可选品牌（有才加）。"""
        parts = [category_ru] if category_ru else []
        parts += core_attrs
        title = " ".join(parts).strip()
        return title
