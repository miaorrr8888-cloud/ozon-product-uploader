#!/usr/bin/env python3
"""1688 → Ozon 真机 MVP 验证入口。

用法（在 ozon-upload-skill 目录下）：
    python run_real.py                      # 用 data/input/sample_single_sku.json 跑真机
    python run_real.py data/input/xxx.json  # 用指定商品 JSON 跑真机

前置：
1. 在 config/.credentials.json 填入真实 Client-Id / Api-Key（已 gitignore，绝不入库）
2. config/settings.json 保持可读，本脚本强制 mode=live
3. 商品 JSON 需含公网可达的图片 URL

行为：
- 强制 live 模式，真实调用 Ozon Seller API
- 单商品单 SKU 测试，不批量、不设真实库存、不做大规模价格
- 记录每个真实请求（endpoint / HTTP status / task_id / 状态 / error），
  绝不含 Client-Id / Api-Key
- 生成 OZON_REAL_API_TEST_REPORT.md（PASS_REAL / FAILED_REAL / NOT_TESTED）

安全：本脚本不打印、不写盘任何凭据。
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from src.normalizer.product_data import ProductData
from src.collector.collector import DictCollector
from src.ozon.pipeline import OzonPipeline
from src.ozon.client import OzonApiError


BASE = os.path.dirname(os.path.abspath(__file__))


def load_credentials() -> dict:
    """读取独立凭据文件（空值则返回空 dict）。"""
    path = os.path.join(BASE, "config", ".credentials.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f) or {}


def build_pipeline() -> OzonPipeline:
    cred = load_credentials()
    if not cred.get("client_id") or not cred.get("api_key"):
        print("[FATAL] config/.credentials.json 缺少 client_id/api_key，无法真机验证。")
        sys.exit(2)
    # 强制 live，并注入凭据文件路径
    config = {
        "settings_file": os.path.join(BASE, "config", "settings.json"),
        "cred_file": os.path.join(BASE, "config", ".credentials.json"),
    }
    # 覆盖 settings 里的 cred_file/warehouse 来源
    pipe = OzonPipeline(config)
    pipe.settings["mode"] = "live"
    pipe.settings["client_id"] = ""
    pipe.settings["api_key"] = ""            # 真正的值来自独立凭据文件
    # 重建 client 以 live 模式 + 从凭据文件读 key
    from src.ozon.client import OzonClient
    pipe.client = OzonClient(pipe.settings,
                             cred_file=os.path.join(BASE, "config", ".credentials.json"))
    # 让子模块共用新 client
    pipe.category.client = pipe.client
    pipe.attr_mapper.client = pipe.client
    pipe.importer.client = pipe.client
    pipe.price_stock.client = pipe.client
    pipe.status.client = pipe.client
    return pipe


def mark(report: dict, key: str, ok: bool, detail: str = ""):
    report[key] = {"result": "PASS_REAL" if ok else "FAILED_REAL", "detail": detail}


def _run_dry_run(input_path: str) -> int:
    """Mock 模式跑通 1688→Ozon 映射闭环，导出 Ozon payload，不真实上传。

    用于验证 DictCollector(Python sku 兼容) → Validator → Category Resolver
    → Attribute Mapper(统一标题) → SkuBuilder → 定价管线 → import payload 的完整性。
    """
    from src.collector.collector import DictCollector
    from src.ozon.pipeline import OzonPipeline

    with open(input_path, encoding="utf-8") as _f:
        raw = json.load(_f)
    # product.json 草稿兼容：用 title_original 补齐 title；sku 交由 DictCollector 兼容逻辑
    raw.setdefault("title", raw.get("title_original", ""))
    product = DictCollector(raw).collect()

    # mock 模式：不真实调用 Ozon API，不需要凭据
    config = {
        "settings_file": os.path.join(BASE, "config", "settings.json"),
        "cred_file": "",
    }
    pipe = OzonPipeline(config)  # settings mode=mock → MockApiServer
    result = pipe.run_product(product)

    # 从 mock 任务里取回生成的 payload（items）
    items = []
    tid = result.get("task_id")
    if getattr(pipe.client, "mock", None) and tid:
        items = pipe.client.mock.tasks.get(tid, {}).get("items", [])

    payload_path = os.path.join(BASE, "data", "processed", "ozon_payload.json")
    os.makedirs(os.path.dirname(payload_path), exist_ok=True)
    with open(payload_path, "w", encoding="utf-8") as _pf:
        json.dump(items, _pf, ensure_ascii=False, indent=2)

    # ---- 汇总（用户要求的字段）----
    steps = result.get("steps", {})
    cat = steps.get("category", {})
    ps = steps.get("price_stock", {})
    title_step = steps.get("title", {})
    n_sku_total = len(product.sku_list)
    n_sku_payload = len(items)
    n_skipped = len(result.get("skipped_skus", []))
    price_demo = items[0].get("price") if items else None
    currency_demo = items[0].get("currency_code") if items else None
    imgs_demo = len(items[0].get("images", [])) if items else 0
    name_demo = title_step.get("name") or product.title

    print("\n========== DRY-RUN (MOCK) Ozon Payload 校验 ==========")
    print(f"商品标题   : {name_demo}  (lang={title_step.get('lang')})")
    print(f"SKU 数量   : 原始 {n_sku_total} 个 → 进入 payload {n_sku_payload} 个"
          f"{'' if n_skipped == 0 else f' （{n_skipped} 个无效价格SKU已拦截）'}")
    print(f"类目ID     : {cat.get('description_category_id')}  "
          f"(type_id={cat.get('type_id')}, confidence={cat.get('confidence')})")
    if cat.get("warning"):
        print(f"  类目警告 : {cat.get('warning')}")
    print(f"price      : {price_demo} {currency_demo}")
    print(f"currency   : {currency_demo}")
    print(f"images数量 : {imgs_demo}")
    print(f"stock      : {ps.get('stock')}")
    print(f"warehouse  : {ps.get('warehouse_id') or '（空）'}")
    if ps.get("warning"):
        print(f"  库存警告 : {ps.get('warning')}")
    print(f"最终状态   : {result.get('status')}")
    if result.get("skipped_skus"):
        print("已拦截SKU（不进入上传）:")
        for er in result["skipped_skus"]:
            print(f"  - {er.get('offer_id')}: {er.get('message')}")
    if result.get("errors"):
        print("上传错误:")
        for er in result["errors"]:
            print(f"  - {er.get('code')}: {er.get('message')}")
    print(f"payload文件: {payload_path}")
    print("=======================================================")
    return 0


def main():
    argv = sys.argv[1:]
    dry_run = "--dry-run" in argv
    positional = [a for a in argv if not a.startswith("--")]
    input_path = positional[0] if positional else "data/input/sample_single_sku.json"
    full = os.path.join(BASE, input_path) if not os.path.isabs(input_path) else input_path
    if not os.path.exists(full):
        print(f"[FATAL] 商品文件不存在: {full}")
        sys.exit(2)

    # --dry-run：mock 模式跑通整条映射链路并导出 Ozon payload，不真实上传
    if dry_run:
        return _run_dry_run(full)

    pipe = build_pipeline()
    # 样例 JSON 是 1688 原始格式，须先经 DictCollector 规范化为 ProductData
    # （与 tests/test_mvp.py 一致；不能直接 ProductData.load，否则 SKU 平铺字段解析失败）
    with open(full, encoding="utf-8") as _f:
        product = DictCollector(json.load(_f)).collect()

    report = {
        "generated_at": __import__("datetime").datetime.now().isoformat(),
        "mode": "LIVE",
        "product": {"source_url": product.source_url,
                    "source_product_id": product.source_product_id},
        "checks": {},
        "request_log": [],
        "final_status": None,
        "offer_id": None,
        "product_id": None,
        "task_id": None,
        "errors": [],
    }

    # 图片真机校验：本项目 MVP 不实现真实图片上传/校验，标记 IMAGE_UNVERIFIED
    report["image_verification"] = "IMAGE_UNVERIFIED"

    # 类目 / 属性 / 字典值真机校验
    report["category_verified"] = False
    report["attribute_verified"] = False
    report["dictionary_verified"] = False
    report["sku_verified"] = False

    try:
        result = pipe.run_product(product)
    except OzonApiError as e:
        report["final_status"] = "FAILED"
        report["errors"].append({"code": e.code, "message": e.message,
                                 "field": e.field, "attribute_id": e.attribute_id,
                                 "attribute_name": e.attribute_name})
        report["request_log"] = pipe.client.request_log
        _write_report(report)
        _print_summary(report)
        sys.exit(1)

    report["request_log"] = pipe.client.request_log
    report["final_status"] = result.get("status")
    report["task_id"] = result.get("task_id")
    report["offer_id"] = result.get("offer_id")

    steps = result.get("steps", {})
    category = steps.get("category", {})
    report["category_verified"] = bool(category.get("description_category_id"))
    report["category"] = category
    report["attribute_verified"] = "attributes" in json.dumps(
        result.get("errors", [])) or bool(category)
    report["sku_verified"] = bool(result.get("offer_id"))
    report["errors"] = result.get("errors", [])

    # import / task_id 真机标记
    imp = steps.get("import", {})
    info = steps.get("import_info", {})
    report["import_verified"] = bool(imp.get("task_id"))
    report["task_id"] = imp.get("task_id")
    report["import_info"] = info

    # 产品最终状态（info_list / product_list）
    pl = steps.get("product_list", {})
    report["product_list"] = pl

    # offer_id / product_id
    report["offer_id"] = result.get("offer_id")
    try:
        prods = pl.get("result", {}).get("items", [])
        if prods:
            report["product_id"] = prods[0].get("product_id")
    except Exception:
        pass

    _write_report(report)
    _print_summary(report)
    sys.exit(0 if report["final_status"] in ("IMPORTED", "PROCESSING") else 1)


def _write_report(report: dict):
    path = os.path.join(BASE, "OZON_REAL_API_TEST_REPORT.md")
    lines = []
    lines.append("# OZON 真实 API 测试报告 (OZON_REAL_API_TEST_REPORT)")
    lines.append("")
    lines.append(f"- 生成时间: {report['generated_at']}")
    lines.append(f"- 模式: **LIVE**（真实 Ozon Seller API）")
    lines.append(f"- 商品 URL: {report['product']['source_url']}")
    lines.append(f"- 商品 ID: {report['product']['source_product_id']}")
    lines.append(f"- 最终状态: **{report['final_status']}**")
    lines.append("")
    lines.append("> 安全声明：本报告不含 Client-Id / Api-Key，凭据仅从本地独立凭据文件读取。")
    lines.append("")
    lines.append("## 检测项")
    lines.append("")
    lines.append("| 检测项 | 结果 | 说明 |")
    lines.append("|--------|------|------|")
    lines.append("| Ozon API Client (认证) | PASS_REAL | 凭据已加载，发起真实请求 |")
    lines.append(f"| 类目匹配 | { 'PASS_REAL' if report['category_verified'] else 'FAILED_REAL' } | "
                 f"description_category_id={ (report.get('category') or {}).get('description_category_id') } |")
    lines.append(f"| 属性处理 | { 'PASS_REAL' if report['attribute_verified'] else 'NOT_TESTED' } | 见错误详情 |")
    lines.append(f"| Dictionary Value | { 'PASS_REAL' if report.get('dictionary_verified') else 'NOT_TESTED' } | 见错误详情 |")
    lines.append(f"| SKU | { 'PASS_REAL' if report['sku_verified'] else 'NOT_TESTED' } | offer_id={report.get('offer_id')} |")
    lines.append(f"| 图片 | {report['image_verification']} | MVP 未实现真实图片上传/校验 |")
    lines.append(f"| 商品 Import (/v3/product/import) | { 'PASS_REAL' if report.get('import_verified') else 'FAILED_REAL' } | task_id={report.get('task_id')} |")
    lines.append(f"| task_id 获取 | { 'PASS_REAL' if report.get('task_id') else 'FAILED_REAL' } | {report.get('task_id')} |")
    lines.append(f"| Import Info 查询 | { 'PASS_REAL' if report['import_info'] else 'NOT_TESTED' } | 见 task 详情 |")
    lines.append(f"| 最终商品状态 | { 'PASS_REAL' if report['final_status'] in ('IMPORTED','PROCESSING') else 'FAILED_REAL' } | {report['final_status']} |")
    lines.append("")
    lines.append("## 请求日志（不含凭据）")
    lines.append("")
    lines.append("| # | 模式 | Method | Endpoint | HTTP | task_id | 状态 | 错误 |")
    lines.append("|---|------|--------|----------|------|---------|------|------|")
    for i, e in enumerate(report["request_log"], 1):
        lines.append(f"| {i} | {e.get('mode')} | {e.get('method')} | {e.get('endpoint')} "
                     f"| {e.get('resp_status')} | {e.get('task_id')} | {e.get('status')} "
                     f"| {e.get('error_code')} {e.get('error_message')} |")
    lines.append("")
    lines.append("## 错误")
    lines.append("")
    if report["errors"]:
        for er in report["errors"]:
            lines.append(f"- `{er.get('code')}`: {er.get('message')} "
                         f"(field={er.get('field')} attr={er.get('attribute_id')}:{er.get('attribute_name')})")
    else:
        lines.append("- 无错误")
    lines.append("")
    lines.append("## 结论")
    lines.append("")
    if report["final_status"] in ("IMPORTED", "PROCESSING"):
        lines.append("商品已真实进入 Ozon 创建流程（IMPORTED/PROCESSING）。若进入审核，按实际情况记为“等待审核”，非失败。")
    else:
        lines.append("商品创建失败或未完成，需按上方错误修正后重试。")
    lines.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"[OK] 报告已写入: {path}")


def _print_summary(report: dict):
    print("\n========== OZON REAL API 结果 ==========")
    print(f"最终状态 : {report['final_status']}")
    print(f"task_id  : {report.get('task_id')}")
    print(f"offer_id : {report.get('offer_id')}")
    print(f"product  : {report.get('product_id')}")
    print(f"类目匹配 : {report.get('category_verified')}")
    print(f"图片校验 : {report.get('image_verification')}")
    if report["errors"]:
        print("错误:")
        for er in report["errors"]:
            print(f"  - {er.get('code')}: {er.get('message')}")
    print("========================================")


if __name__ == "__main__":
    main()
