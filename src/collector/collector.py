"""1688 商品采集器。

MVP 阶段提供两种数据来源：
1. DictCollector：从内存 dict（或 JSON 文件）构造 ProductData（用于无网络测试整条链路）
2. Live1688Collector：真实 1688 采集占位（属第二阶段，需 Playwright CDP）

原则：无法可靠获取的数据标记为 MISSING 或 NEEDS_REVIEW，绝不虚构。
"""
from __future__ import annotations

from typing import Optional

from ..normalizer.product_data import ProductData, SkuItem


class Collector:
    """采集器基类：子类实现 collect() 返回 ProductData。"""

    def collect(self, url: str) -> ProductData:
        raise NotImplementedError


class DictCollector(Collector):
    """从内存 dict（或 JSON 文件）构造 ProductData，供离线验证链路。"""

    def __init__(self, raw: dict):
        self.raw = raw

    def collect(self, url: str = "") -> ProductData:
        raw = self.raw
        # 兼容两种来源：原始采集用 sku_list，product.json 草稿用 sku
        skus = raw.get("sku_list") or raw.get("sku") or []

        sku_items = []
        for i, sku in enumerate(skus, start=1):
            vattrs = {}
            if sku.get("color"):
                vattrs["颜色"] = sku["color"]
            if sku.get("size"):
                vattrs["尺码"] = sku["size"]
            sku_items.append(SkuItem(
                seller_sku=sku.get("seller_sku", f"SKU{i:04d}"),
                variant_attributes=vattrs,
                price=sku.get("price"),
                stock=sku.get("stock"),
                image=sku.get("image_url") or sku.get("image", ""),
                barcode=sku.get("barcode", ""),
                source_sku_id=sku.get("source_sku_id"),
            ))

        p = ProductData(
            source_url=raw.get("source_url", url),
            source_platform="1688",
            source_product_id=raw.get("source_product_id", ""),
            source_product_name=raw.get("title", ""),
            title=raw.get("title", ""),
            description=raw.get("description", ""),
            brand=raw.get("brand"),
            category=raw.get("category", ""),
            images=raw.get("images") or [],
            main_image=raw.get("main_image", ""),
            attributes=raw.get("attributes") or {},
            sku_list=sku_items,
            variants=raw.get("variants") or {},
            purchase_price=raw.get("purchase_price"),
            currency=raw.get("currency", "RUB"),
            stock=raw.get("stock"),
            weight_g=raw.get("weight_g"),
            length_mm=raw.get("length_mm"),
            width_mm=raw.get("width_mm"),
            height_mm=raw.get("height_mm"),
            barcode=raw.get("barcode", ""),
        )
        return p


class Live1688Collector(Collector):
    """真实 1688 采集占位。MVP 不实现，需 Playwright CDP + 登录 Profile。"""

    def collect(self, url: str) -> ProductData:
        raise NotImplementedError(
            "Live1688Collector 属第二阶段：需 Playwright CDP 连接已登录 Chrome 采集真实页面。"
            "MVP 阶段请使用 DictCollector 或样例 JSON。"
        )
