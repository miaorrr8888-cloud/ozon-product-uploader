"""统一中间层 ProductData 模型。

所有来源（1688 等）采集到的原始数据必须先转成 ProductData，
再由 Ozon 侧模块消费。禁止将 1688 原始数据直接喂给 Ozon API。

来源字段不可靠时置 None，并交给 validator 标记 MISSING / NEEDS_REVIEW，
绝不编造。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class SkuItem:
    """单个 SKU（一个颜色×尺寸 组合 = 一个 SKU）。"""
    seller_sku: str                    # offer_id（卖家唯一码，每个变体不同）
    variant_attributes: dict = field(default_factory=dict)  # {attribute名: 值} 如 {颜色: 黑}
    price: Optional[float] = None      # 建议售价（卢布整数）
    stock: Optional[int] = None        # 库存
    image: Optional[str] = None        # SKU 图（公网 URL）
    barcode: Optional[str] = None      # GTIN/EAN，无则留空
    source_sku_id: Optional[str] = None


@dataclass
class ProductData:
    """统一商品中间层。"""
    source_url: str = ""
    source_platform: str = "1688"
    source_product_id: str = ""
    source_product_name: str = ""

    title: str = ""
    description: str = ""
    brand: Optional[str] = None        # 无品牌 = None，绝不自动创造

    category: str = ""                 # 1688 类目名
    category_id: Optional[str] = None  # 1688 thirdCategoryId

    images: list = field(default_factory=list)        # 公网 URL 列表
    main_image: Optional[str] = None
    attributes: dict = field(default_factory=dict)    # 1688 属性 {名: 值}

    sku_list: list = field(default_factory=list)      # list[SkuItem]
    variants: dict = field(default_factory=dict)      # 变体维度 {颜色: [...], 尺码: [...]}

    purchase_price: Optional[float] = None            # 采购价（CNY）
    suggested_price: Optional[float] = None           # 建议售价（RUB）
    currency: str = "RUB"

    stock: Optional[int] = None
    weight_g: Optional[int] = None
    length_mm: Optional[int] = None
    width_mm: Optional[int] = None
    height_mm: Optional[int] = None

    barcode: Optional[str] = None

    upload_status: str = "DRAFT"
    upload_error: Optional[dict] = None   # {code, message, field, attribute_id, attribute_name, suggested_fix}
    ozon_product_id: Optional[str] = None
    ozon_task_id: Optional[str] = None
    ozon_offer_id: Optional[str] = None

    # ---- 校验标记 ----
    missing_fields: list = field(default_factory=list)      # 缺失字段名
    review_fields: list = field(default_factory=list)       # 需人工复核字段名

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def from_dict(cls, d: dict) -> "ProductData":
        d = dict(d)
        skus = [SkuItem(**s) if isinstance(s, dict) else s for s in d.pop("sku_list", [])]
        obj = cls(**d)
        obj.sku_list = skus
        return obj

    @classmethod
    def load(cls, path: str) -> "ProductData":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))
