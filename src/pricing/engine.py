"""Pricing Engine（配置化，不硬编码）。

统一定价管线：
    采购价(CNY) → 汇率转换 → 平台费率 + 目标利润 → Ozon 目标币种价格

设计原则：
- 禁止 int() 截断价格；结果保留两位小数（字符串/浮点均 2 位）。
- 目标币种来自 settings.default_currency（默认 CNY）；仅当目标币种为 RUB 时使用
  config 中的 fx_rate_cny_to_rub，CNY 则汇率为 1（不二次换算）。
- 异常保护：采购价为空 / <=0 / 目标价低于合理下限 → 抛 PricingError，
  由上层阻断该 SKU 进入上传（绝不假装成功）。
"""
from __future__ import annotations

import json
import os
from typing import Optional


class PricingError(Exception):
    """定价异常：价格为空 / 非法 / 低于合理范围，必须阻断上传。"""


class PricingEngine:
    def __init__(self, config_path: str):
        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
        self.cfg = cfg
        # 目标币种：默认与 settings.default_currency 对齐（CNY）
        self.target_currency = self.cfg.get("target_currency", "CNY")

    def set_target_currency(self, currency: str) -> None:
        self.target_currency = currency or self.target_currency

    def load_from_product(self, product) -> None:
        """从 ProductData 读取采购价，写入成本项（若有）。"""
        if product.purchase_price is not None:
            self.cfg["cost_items"]["purchase_price_cny"] = float(product.purchase_price)

    # ---- 汇率 ----
    def _fx_rate(self) -> float:
        """CNY → 目标币种汇率。CNY 目标=1（不换算）；RUB 取 config。"""
        if self.target_currency == "CNY":
            return 1.0
        # 其它币种在 config 增加 fx_rate_cny_to_xxx 即可扩展
        return float(self.cfg.get("fx_rate_cny_to_rub", 12.5))

    # ---- 核心：统一定价管线 ----
    def price_for_target(self, purchase_price_cny: Optional[float]) -> float:
        """采购价(CNY) → 汇率 → 平台费率+利润 → 目标币种价（2 位小数）。

        返回浮点（已 round 2）。异常时抛 PricingError。
        """
        if purchase_price_cny is None:
            raise PricingError("采购价为空，无法计算目标价")
        if not isinstance(purchase_price_cny, (int, float)):
            raise PricingError(f"采购价类型非法: {type(purchase_price_cny)}")
        if purchase_price_cny <= 0:
            raise PricingError(f"采购价 <= 0: {purchase_price_cny}")

        c = self.cfg["cost_items"]
        fee_pct = self.cfg.get("platform_fee_percent", 15) / 100
        margin_pct = self.cfg.get("target_margin_percent", 30) / 100

        # 总成本(CNY) = 采购价 + 国内物流 + 包装 + 国际物流
        total_cny = (float(purchase_price_cny)
                     + float(c.get("domestic_shipping_cny", 0))
                     + float(c.get("packaging_cny", 0))
                     + float(c.get("international_shipping_cny", 0)))

        # 折算目标币种
        cost_target = total_cny * self._fx_rate()
        # 保本售价（覆盖平台费率）
        breakeven = cost_target / (1 - fee_pct) if (1 - fee_pct) else cost_target
        # 目标售价（叠加目标利润）
        target = breakeven / (1 - margin_pct) if (1 - margin_pct) else breakeven
        # 禁止截断：保留两位小数
        target = round(target, 2)

        self._validate_target(target)
        return target

    def _validate_target(self, price: float) -> None:
        """异常保护：目标价空 / <=0 / 低于合理下限 → 阻断。"""
        if price is None:
            raise PricingError("目标价为空")
        if price <= 0:
            raise PricingError(f"目标价 <= 0: {price}")
        min_price = float(self.cfg.get("min_listing_price", 0.01))
        if price < min_price:
            raise PricingError(
                f"目标价 {price} {self.target_currency} 低于合理下限 {min_price}"
            )

    # ---- 衍生价格（统一 2 位小数，禁止 int 截断）----
    def old_price_target(self, price: float) -> float:
        """划线价 = 目标价 × old_price_ratio（需与原价差≥5% 才显示折扣）。"""
        return round(float(price) * self.cfg.get("old_price_ratio", 1.15), 2)

    def min_price_target(self, price: float) -> float:
        """价格底线 = 目标价 × min_price_ratio。"""
        return round(float(price) * self.cfg.get("min_price_ratio", 0.6), 2)

    # ---- 向后兼容（旧接口，内部已不使用；保留以防其它引用）----
    def recommended_price_rub(self) -> int:
        base = self.cfg["cost_items"].get("purchase_price_cny", 0)
        return int(round(self.price_for_target(base))) if base else 0

    def old_price_rub(self, price: int) -> int:
        return int(round(self.old_price_target(price)))
