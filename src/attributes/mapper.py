"""属性映射编排：把 ProductData 的属性映射为 Ozon attributes[]。

1688 属性（中文）→ Ozon 属性（俄语 + dictionary_value_id）。
关键：
- 字典属性(dictionary_id>0)：必须查字典拿 dictionary_value_id，禁止手写/猜值
- 品牌(attribute id=85)：中文无品牌 → 不造品牌；若类目必填品牌，映射为 "Нет бренда"（无品牌），需人工确认
- 名称/描述：通过 attributes 或 name/description 字段上传
"""
from __future__ import annotations

from typing import List, Optional

from ..ozon.client import OzonClient
from ..ozon.attributes import AttributeManager
from ..ozon.dictionary import DictionaryResolver
from ..translator.localizer import ProductLocalizer
from ..normalizer.product_data import ProductData


class AttributeMapper:
    """类目属性拉取 + 1688 属性映射 + 字典值解析。"""

    # 固定属性 ID（Ozon 标准）
    ATTR_BRAND = 85
    ATTR_NAME = 4180        # Название
    ATTR_DESCRIPTION = 4191  # Аннотация（简介）
    ATTR_COLOR = 10096      # Цвет
    ATTR_TYPE = 8229        # Тип

    def __init__(self, client: OzonClient, localizer: Optional[ProductLocalizer] = None):
        self.client = client
        self.attrs = AttributeManager(client)
        self.dict = DictionaryResolver(client)
        self.localizer = localizer or ProductLocalizer()

    def build_attributes(self, product: ProductData, resolved: dict,
                         sku=None, name_override: Optional[str] = None) -> dict:
        """为单个商品/变体生成 attributes[] + name/description。

        resolved: CategoryResolver.find_leaf 的结果
        sku: 可选，变体 SKU（含 variant_attributes）
        返回: {"attributes": [...], "name": "...", "description": "..."}
        """
        desc_id = resolved.get("description_category_id")
        type_id = resolved.get("type_id")
        if not desc_id or not type_id:
            raise ValueError("类目未解析（NEEDS_REVIEW），无法映射属性")

        schema = self.attrs.get_attributes(desc_id, type_id)
        attrs = []

        # 1) 品牌：无品牌 → 尝试字典 "Нет бренда"；找不到则不传（留给审核）
        if product.brand:
            b = self._resolve_dict(self.ATTR_BRAND, desc_id, type_id, product.brand)
            if b:
                attrs.append(self.attrs.build_attribute(self.ATTR_BRAND, b["value"], b["dictionary_value_id"]))
            else:
                attrs.append(self.attrs.build_attribute(self.ATTR_BRAND, product.brand))
        else:
            nb = self._resolve_dict(self.ATTR_BRAND, desc_id, type_id, "Нет бренда")
            if nb:
                attrs.append(self.attrs.build_attribute(self.ATTR_BRAND, nb["value"], nb["dictionary_value_id"]))
            # 找不到"无品牌"则不强加

        # 2) 颜色（字典属性，来自变体或多值）
        color = None
        if sku and "颜色" in (sku.variant_attributes or {}):
            color = sku.variant_attributes["颜色"]
        elif product.attributes.get("颜色"):
            color = product.attributes["颜色"]
        if color:
            c = self._resolve_dict(self.ATTR_COLOR, desc_id, type_id, color)
            if c:
                attrs.append(self.attrs.build_attribute(self.ATTR_COLOR, c["value"], c["dictionary_value_id"]))
            else:
                # 未命中字典：不硬传，进 NEEDS_REVIEW
                print(f"[属性] 颜色 '{color}' 未命中 Ozon 字典，跳过（NEEDS_REVIEW）")

        # 3) 类型（自由属性）：用 1688 category 兜底，若 schema 含 Тип
        if any(a.get("id") == self.ATTR_TYPE for a in schema):
            type_val = product.attributes.get("类型") or product.category
            if type_val:
                attrs.append(self.attrs.build_attribute(self.ATTR_TYPE,
                                                        self.localizer.to_russian(type_val)))

        # 4) 尺寸（字典/自由，来自变体）
        if sku and "尺码" in (sku.variant_attributes or {}):
            size = sku.variant_attributes["尺码"]
            attrs.append(self.attrs.build_attribute(22390, size))  # Модель 兜底放尺寸文本

        # 名称与描述（Ozon 用 name/description 顶级字段，也可用 attributes）
        # 统一标题流程：优先使用 TitleOptimizer 产出的多语言标题（name_override），
        # 删除上传阶段独立 localizer.build_ozon_title 的覆盖；localizer 仅作兜底。
        if name_override:
            name = name_override
        else:
            name = self.localizer.build_ozon_title(
                resolved.get("category_name", ""),
                self._core_words(product, color),
                product.brand or "")
            name = name or self.localizer.clean_title(product.title)

        description = self.localizer.to_russian(product.description) or product.description

        return {"attributes": attrs, "name": name, "description": description}

    def _core_words(self, product: ProductData, color: Optional[str]) -> list:
        words = []
        if color:
            words.append(self.localizer.to_russian(color))
        for k, v in (product.attributes or {}).items():
            if k in ("颜色", "类型", "尺码"):
                continue
            ru = self.localizer.to_russian(v)
            if ru and ru != v:
                words.append(ru)
        return words[:4]

    def _resolve_dict(self, attribute_id: int, desc_id: int, type_id: int,
                      target: str) -> dict:
        """查字典，匹配中文/英文/俄语目标值。返回 {dictionary_value_id, value} 或 {}。"""
        candidates = [target]
        # 尝试把中文/英文翻译成俄语再匹配（词表）
        try:
            ru = self.localizer.to_russian(target)
            if ru and ru.lower() != target.lower():
                candidates.append(ru)
        except Exception:
            pass
        for cand in candidates:
            try:
                hit = self.dict.find_value(attribute_id, desc_id, type_id, cand)
                if hit:
                    return hit
            except Exception as e:
                print(f"[属性] 字典查询失败 attr={attribute_id} target={cand}: {e}")
        return {}
