"""SKU 构建器。

Ozon 无"父商品+子SKU"的变体层级：每个 offer_id 是一个独立商品。
多 SKU 通过 attributes 里的多值属性（如颜色、尺寸）关联成"变体组"。

MVP 规则：
- 单 SKU 商品：只生成一个 item（offer_id = seller_sku）
- 多 SKU 商品：为每个 SkuItem 生成一个独立 item（offer_id 唯一）
- 绝不为不存在的组合机械生成 SKU

每个 item 是 /v3/product/import items[] 里的一个元素（未含属性，由属性映射填充）。
"""
from __future__ import annotations

import hashlib
from typing import List

from ..normalizer.product_data import ProductData, SkuItem


class SkuBuilder:
    """把 ProductData 的 sku_list 展开为 Ozon import items（未含属性/图片/价格）。"""

    def build_base_items(self, product: ProductData) -> List[dict]:
        items: List[dict] = []
        if product.sku_list:
            for sku in product.sku_list:
                items.append({
                    "offer_id": sku.seller_sku,
                    "price": None,      # 由 pricing 填充
                    "old_price": None,
                    "vat": "0",
                    "currency_code": "RUB",
                    "images": [],
                    "attributes": [],
                    "barcode": sku.barcode or product.barcode or "",
                    "_sku": sku,        # 内部引用，交给属性/图片/价格阶段
                })
        else:
            offer = product.source_product_id or self._hash(product.source_url)
            items.append({
                "offer_id": offer,
                "price": None,
                "old_price": None,
                "vat": "0",
                "currency_code": "RUB",
                "images": [],
                "attributes": [],
                "barcode": product.barcode or "",
                "_sku": None,
            })
        return items

    @staticmethod
    def _hash(url: str) -> str:
        return "offer-" + hashlib.md5(url.encode()).hexdigest()[:10]
