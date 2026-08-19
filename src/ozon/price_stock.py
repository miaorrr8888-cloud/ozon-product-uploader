"""Ozon 价格与库存模块。

- POST /v1/product/import/prices：更新价格（price 为卢布整数/字符串）
- POST /v2/products/stocks：更新库存（需 warehouse_id；设库存后才真正可售）
"""
from __future__ import annotations

from .client import OzonClient


class PriceStockManager:
    """价格与库存更新。"""

    def __init__(self, client: OzonClient):
        self.client = client

    def update_price(self, offer_id: str, price: int,
                     old_price: int = 0, min_price: int = 0,
                     currency_code: str = "RUB") -> dict:
        prices = [{
            "offer_id": offer_id,
            "price": str(price),          # 卢布整数，字符串
            "currency_code": currency_code,
            "auto_action_enabled": "UNKNOWN",
        }]
        if old_price:
            prices[0]["old_price"] = str(old_price)
        if min_price:
            prices[0]["min_price"] = str(min_price)
        return self.client.request("POST", "/v1/product/import/prices",
                                   {"prices": prices})

    def update_stock(self, offer_id: str, stock: int,
                     warehouse_id: str, product_id: int = 0) -> dict:
        stocks = [{
            "offer_id": offer_id,
            "stock": stock,
            "warehouse_id": warehouse_id,
        }]
        if product_id:
            stocks[0]["product_id"] = product_id
        return self.client.request("POST", "/v2/products/stocks",
                                   {"stocks": stocks})

    def list_warehouses(self) -> list:
        resp = self.client.request("POST", "/v1/warehouse/list")
        return resp.get("result", [])
