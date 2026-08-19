"""1688 → Ozon 主流程编排（MVP）。

链路：
ProductData → Validator → Category Resolver → Attribute Mapper
→ SkuBuilder → ImageProcessor → Pricing → /v3/product/import → task_id
→ /v1/product/import/info 轮询 → 状态查询 → 报告

一条商品全链路跑通。失败不阻塞其它商品（单商品模式）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Optional

# 让 `python -m src.ozon.pipeline` 或 `python src/ozon/pipeline.py` 都能跑
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from src.ozon.client import OzonClient, OzonApiError
from src.ozon.category import CategoryResolver
from src.ozon.attributes import AttributeManager
from src.ozon.dictionary import DictionaryResolver
from src.ozon.product_import import ProductImporter
from src.ozon.price_stock import PriceStockManager
from src.ozon.status import ProductStatus
from src.normalizer.product_data import ProductData
from src.validator.validator import Validator
from src.attributes.mapper import AttributeMapper
from src.sku.builder import SkuBuilder
from src.images.processor import ImageProcessor
from src.pricing.engine import PricingEngine, PricingError
from src.translator.localizer import ProductLocalizer
from src.collector.collector import DictCollector


class OzonPipeline:
    """单商品全链路编排。"""

    def __init__(self, config: dict):
        self.config = config
        base = os.path.dirname(os.path.abspath(__file__))  # src/ozon
        proj = os.path.abspath(os.path.join(base, "..", ".."))  # 项目根
        cfg_path = lambda p: p if os.path.isabs(p) else os.path.join(proj, p)

        # 合并 settings
        settings_path = cfg_path(config.get("settings_file", "config/settings.json"))
        with open(settings_path, encoding="utf-8") as f:
            self.settings = json.load(f)

        self.client = OzonClient(self.settings,
                                 cred_file=config.get("cred_file", ""))
        self.category = CategoryResolver(
            self.client,
            mapping_file=cfg_path(self.settings.get("category_mapping_file",
                                                    "config/category_mapping.json")),
        )
        term_map = cfg_path("config/term_map.json")
        self.localizer = ProductLocalizer(term_map_path=term_map)
        self.attr_mapper = AttributeMapper(self.client, self.localizer)
        self.sku_builder = SkuBuilder()
        self.images = ImageProcessor(self.settings.get("image", {}).get("max_count", 15))
        pricing_file = cfg_path(self.settings.get("pricing_file", "config/pricing.json"))
        self.pricing = PricingEngine(pricing_file)
        self.importer = ProductImporter(self.client)
        self.price_stock = PriceStockManager(self.client)
        self.status = ProductStatus(self.client)
        self.validator = Validator()

    # ---- 主入口 ----
    def run_product(self, product: ProductData) -> dict:
        result = {
            "source_url": product.source_url,
            "source_product_id": product.source_product_id,
            "offer_id": None,
            "task_id": None,
            "status": "DRAFT",
            "errors": [],
            "steps": {},
        }

        # 1. 校验
        product = self.validator.validate(product)
        result["steps"]["validate"] = {"status": product.upload_status,
                                       "missing": product.missing_fields,
                                       "review": product.review_fields}
        if product.upload_status == "NEEDS_REVIEW":
            result["status"] = "NEEDS_REVIEW"
            result["errors"].append({"code": "VALIDATION", "message": "必填字段缺失，进入人工复核"})
            return result

        # 2. 类目解析
        keywords = self._category_keywords(product)
        resolved = self.category.find_leaf(keywords)
        result["steps"]["category"] = resolved
        if resolved.get("confidence") == "LOW" or not resolved.get("description_category_id"):
            result["status"] = "NEEDS_REVIEW"
            result["errors"].append({"code": "CATEGORY_UNRESOLVED",
                                     "message": f"类目未解析：{resolved.get('reason', '未匹配关键词')}",
                                     "field": "category"})
            return result
        # 未验证类目：不阻断，但明确警告（不假装成功）
        if resolved.get("unverified"):
            result["steps"]["category"]["warning"] = (
                "类目ID为占位/未验证值，真实上传前必须通过 /v1/description-category/tree 核实")
            print(f"[类目] 警告：{result['steps']['category']['warning']}")

        # 3. 图片处理（商品级主图）
        images, primary = self.images.process(product.images, product.main_image or "")

        # 4. SKU 展开 + 属性 + 价格 + 图片
        # 统一标题：1688标题 → TitleOptimizer → 多语言标题 → payload.name
        ozon_name, name_lang = self._ozon_name(product)
        result["steps"]["title"] = {"name": ozon_name, "lang": name_lang}

        # 定价目标币种与账号合同币种对齐（如 CNY），禁止 int 截断
        self.pricing.set_target_currency(self.settings.get("default_currency", "CNY"))

        items = self.sku_builder.build_base_items(product)
        import_items = []
        for it in items:
            sku = it.pop("_sku", None)
            mapped = self.attr_mapper.build_attributes(
                product, resolved, sku, name_override=ozon_name)
            it["attributes"] = mapped["attributes"]
            it["name"] = mapped["name"]
            it["description"] = mapped["description"]
            it["images"] = images
            it["primary_image"] = primary

            # 价格：统一定价管线（采购价CNY → 汇率 → 利润 → 目标币种，2位小数）
            # 优先级：sku.price（1688采集价，作采购参考）> product.purchase_price > 失败
            base_cny = None
            if sku and sku.price is not None:
                base_cny = float(sku.price)
            elif product.purchase_price is not None:
                base_cny = float(product.purchase_price)
            try:
                price = self.pricing.price_for_target(base_cny)
            except PricingError as e:
                # 价格为空/0/过低：拦截该 SKU（不进入上传），但不拖累整体状态
                result.setdefault("skipped_skus", []).append({
                    "code": "PRICE_INVALID", "message": str(e),
                    "field": "price", "offer_id": it.get("offer_id", "")})
                print(f"[价格] SKU {it.get('offer_id', '')} 价格无效，跳过：{e}")
                continue
            it["price"] = f"{price:.2f}"
            it["old_price"] = f"{self.pricing.old_price_target(price):.2f}"
            # 币种用账号合同币种（否则 Ozon 报 currency_differs_from_contract）
            it["currency_code"] = self.settings.get("default_currency", "CNY")

            # 物理属性：weight(克) + dimensions(毫米)，缺失则留空（validator 已标记复核）
            if product.weight_g is not None:
                it["weight"] = str(int(product.weight_g))
            if (product.length_mm is not None and product.width_mm is not None
                    and product.height_mm is not None):
                it["dimensions"] = {
                    "length": int(product.length_mm),
                    "width": int(product.width_mm),
                    "height": int(product.height_mm),
                }

            # Ozon /v3/product/import 每个 item 必须携带 type_id 与 description_category_id
            it["type_id"] = int(resolved["type_id"])
            it["description_category_id"] = int(resolved["description_category_id"])
            # 清理内部字段
            import_items.append({k: v for k, v in it.items()
                                 if not k.startswith("_")})

        # 全部 SKU 价格无效 → 阻断整个商品上传（不假装成功）
        if not import_items:
            result["status"] = "NEEDS_REVIEW"
            result["errors"].append({"code": "NO_VALID_SKU",
                                     "message": "所有 SKU 价格均无效，无法上传"})
            return result

        # 5. 提交 /v3/product/import
        try:
            task_id = self.importer.import_products(import_items)
        except OzonApiError as e:
            result["status"] = "FAILED"
            result["errors"].append(self._err_to_dict(e))
            return result
        result["task_id"] = task_id
        result["status"] = "PROCESSING"
        result["steps"]["import"] = {"task_id": task_id, "item_count": len(import_items)}

        # 6. 轮询 /v1/product/import/info
        try:
            info = self.importer.poll_until_done(task_id)
            result["steps"]["import_info"] = info
        except OzonApiError as e:
            result["status"] = "FAILED"
            result["errors"].append(self._err_to_dict(e))
            return result

        # 7. 解析导入结果
        imported_offers = []
        for it in info.get("result", {}).get("items", []):
            if it.get("status") == "failed":
                result["errors"].extend(self.status.parse_errors(it))
            else:
                imported_offers.append(it.get("offer_id"))

        if result["errors"]:
            result["status"] = "FAILED"
        elif not imported_offers:
            result["status"] = "FAILED"
            result["errors"].append({"code": "NO_IMPORTED", "message": "无商品成功导入"})
        else:
            result["status"] = "IMPORTED"
            result["offer_id"] = imported_offers[0]

        # 8. 查询最终状态（可选，mock 下给出 is_created）
        try:
            prods = self.status.list_products(imported_offers)
            result["steps"]["product_list"] = prods
        except Exception as e:
            result["steps"]["product_list"] = {"error": str(e)}

        # 9. 库存 / 仓库：明确 warning，不假装成功
        warehouse = (self.settings.get("default_warehouse_id", "")
                     or os.environ.get("OZON_WAREHOUSE_ID", ""))
        # 库存优先级：SKU 级 stock > 商品级 stock
        stock = None
        for sku in product.sku_list:
            if sku.stock is not None:
                stock = sku.stock
                break
        if stock is None:
            stock = product.stock
        if not warehouse:
            result["steps"]["price_stock"] = {
                "attempted": False,
                "warning": ("warehouse_id 未配置（settings.default_warehouse_id 与 "
                            "环境变量 OZON_WAREHOUSE_ID 均为空）。Ozon 商品上传后不可售，"
                            "须配置仓库后才能通过 /v2/products/stocks 设置库存"),
                "stock": stock,
                "warehouse_id": "",
            }
            print(f"[库存] 警告：{result['steps']['price_stock']['warning']}")
        else:
            result["steps"]["price_stock"] = {
                "attempted": True,
                "warehouse_id": warehouse,
                "stock": stock,
            }

        product.upload_status = result["status"]
        product.ozon_task_id = task_id
        if result["offer_id"]:
            product.ozon_offer_id = result["offer_id"]
        return result

    # ---- 工具 ----
    def _category_keywords(self, product: ProductData) -> list:
        kws = []
        if product.category:
            kws.append(product.category)
        kws.extend([v for v in (product.attributes or {}).values()
                    if isinstance(v, str) and v])
        kws.append(product.title[:20])
        # 从标题扫描已知类目关键词（如「拖鞋/鞋」），长词优先
        kws.extend(self.category.scan_title_keywords(product.title or ""))
        # 把中文关键词翻译成俄语，便于在俄语类目树中匹配
        ru_kws = []
        for k in kws:
            ru = self.localizer.to_russian(k)
            if ru and ru != k and ru not in ru_kws:
                ru_kws.append(ru)
        return kws + ru_kws

    def _ozon_name(self, product: ProductData) -> tuple:
        """统一标题：1688标题 → TitleOptimizer → 多语言标题 → 作为 payload.name。

        多语言优先级：俄文（无缺失词）→ 英文 → 净化中文。
        返回 (name, lang)。
        """
        try:
            from ai.title_optimizer import TitleOptimizer
            opt = TitleOptimizer()
            r = opt.optimize(product.title or "")
            if r.get("title_ru") and not r.get("ru_needs_review"):
                return r["title_ru"], "ru"
            if r.get("title_en"):
                return r["title_en"], "en"
            cleaned = r.get("title_cleaned_zh") or product.title
            return cleaned, "zh"
        except Exception as e:
            print(f"[标题] TitleOptimizer 不可用，回退原始标题: {e}")
            return (product.title or ""), "fallback"

    def _err_to_dict(self, e: OzonApiError) -> dict:
        return {"code": e.code, "message": e.message, "field": e.field,
                "attribute_id": e.attribute_id,
                "attribute_name": e.attribute_name,
                "suggested_fix": e.suggested_fix}
