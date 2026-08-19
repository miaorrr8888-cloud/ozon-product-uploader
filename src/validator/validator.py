"""数据校验器。

对 ProductData 做上传前校验，输出：
- missing_fields: 必须补但缺失（进入 NEEDS_REVIEW）
- review_fields: 缺失但不阻塞（提示人工复核）

绝不自动补造数据。
"""
from __future__ import annotations

from typing import List

from ..normalizer.product_data import ProductData


class Validator:
    REQUIRED = ["title", "description", "images"]
    # 建议复核（缺失不阻塞，但会影响可售性/合规）
    REVIEW = ["weight_g", "barcode", "stock", "purchase_price", "brand"]

    def validate(self, product: ProductData) -> ProductData:
        product.missing_fields = []
        product.review_fields = []

        for f in self.REQUIRED:
            val = getattr(product, f, None)
            if not val:
                product.missing_fields.append(f)

        for f in self.REVIEW:
            val = getattr(product, f, None)
            if val in (None, ""):
                product.review_fields.append(f)

        # SKU 维度检查：每个 sku 必须有 seller_sku
        if product.sku_list:
            for sku in product.sku_list:
                if not sku.seller_sku:
                    product.missing_fields.append("sku.seller_sku")
                    break

        product.upload_status = "READY" if not product.missing_fields else "NEEDS_REVIEW"
        return product
