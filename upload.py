#!/usr/bin/env python3
"""1688 → Ozon 一键自动传品入口（upload.py）。

用法：
    python3 upload.py "1688商品链接|商品json"
    python3 upload.py --json data/input/sample_single_sku.json        # 用本地商品 JSON
    python3 upload.py "https://detail.1688.com/offer/xxx.html"        # 尝试抓取
    python3 upload.py --json xxx.json --live                           # 真实上传到 Ozon

流程：
    链接 → 采集商品信息 → data/processed/product.json
        → 标题优化(title_optimizer) → 图片处理(image_processor, 可选)
        → 封装复用已有上传(pipeline.run_product，不复制上传逻辑)
        → output/result.json

安全约定：
    - 默认 dry-run（只生成中间文件与结果草稿，不调用 Ozon /v3/product/import）。
    - 需显式加 --live 才真实上传。绝不打印/持久化凭据。
    - 复用 src/ozon 已有上传链路，不复制上传逻辑；不修改既有 Ozon 逻辑。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Optional

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from ai.title_optimizer import TitleOptimizer
from ai.image_processor import ImageProcessor

RESULT_DIR = os.path.join(BASE, "output")
PROCESSED_DIR = os.path.join(BASE, "data", "processed")


# ---------------- 采集 ----------------
def _find_fetcher_python() -> Optional[str]:
    """定位带 playwright 的解释器（用于子进程 CDP 采集），找不到返回 None。"""
    candidates = [
        os.environ.get("PLAYWRIGHT_PYTHON", ""),
        os.path.join(os.path.dirname(sys.executable), "python3"),
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def _fetch_1688(url: str) -> dict:
    """采集 1688 详情页商品数据。优先 Playwright CDP 复用已登录 Chrome。

    采集后端优先级：
      1. src/collector/1688_fetcher（CDP 连已登录 Chrome，渲染后抓取，识别
         登录/验证码/风控并抛明确错误）—— 通过子进程调用，不污染本进程依赖。
      2. requests 直抓内嵌 JSON（fallback，一般不登录也能拿公开字段）。
    失败抛异常；调用方保持回退到本地 json 的逻辑不变。
    """
    fetcher_py = _find_fetcher_python()
    if fetcher_py:
        try:
            port = os.environ.get("CHROME_CDP_PORT", "9222")
            code = subprocess.run(
                [fetcher_py, "-m", "src.collector.1688_fetcher", url, port],
                capture_output=True, text=True, timeout=60)
            if code.returncode == 0 and code.stdout.strip():
                data = json.loads(code.stdout)
                if data.get("title"):
                    return data
            if code.returncode == 3:  # RequiresLoginError
                hint = "，".join(l for l in code.stderr.splitlines() if l.strip())
                raise ValueError(hint or "1688需要登录或人工验证，请保持浏览器登录状态")
        except ValueError:
            raise
        except Exception as e:
            # CDP 不可用/超时 → 回退 requests
            print(f"[采集] CDP 采集不可用，回退直抓: {e}")
    # fallback：requests 直抓内嵌 JSON
    import requests
    headers = {"User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/124.0 Safari/537.36")}
    r = requests.get(url, timeout=15, headers=headers)
    r.raise_for_status()
    html = r.text
    raw = {}
    # 检测风控/登录页（直抓场景）：详情页或任意页命中验证码/登录特征都要拦
    if any(m in html for m in
            ("验证码", "滑块验证", "安全验证", "请登录", "扫码登录", "punish", "verify")):
        raise ValueError(_need_login_hint(url))
    m = re.search(r"window\.__INIT_DATA__\s*=\s*(\{.*?\})\s*;?</script>", html, re.S)
    if m:
        try:
            data = json.loads(m.group(1))
            raw["title"] = data.get("title") or data.get("offerTitle", "")
            raw["description"] = data.get("offerTextDetail") or data.get("itemDesc", "")
            raw["images"] = data.get("imageList") or []
            # sku 常见于 skuModel / productFeature
            raw["source_product_id"] = data.get("offerId", "")
        except Exception:
            pass
    # 兜底：<title> 提取标题
    if not raw.get("title"):
        tm = re.search(r"<title>(.*?)</title>", html, re.S)
        if tm and "验证码" not in tm.group(1) and "安全" not in tm.group(1):
            raw["title"] = tm.group(1).strip()
    if not raw.get("title"):
        raise ValueError(_need_login_hint(url))
    raw["source_url"] = url
    raw["currency"] = "CNY"
    return raw


def _need_login_hint(url: str) -> str:
    """登录/风控/未解析时统一给出带 CDP 启用指引的明确错误。"""
    host = url.split("//")[-1].split("/")[0] if "//" in url else ""
    if "1688" in host:
        return ("1688需要登录或人工验证，请保持浏览器登录状态。\n"
                "启用方式：先用已登录 1688 的 Chrome 以调试端口重启，再采集——\n"
                "  1) 完全退出当前 Chrome\n"
                "  2) 运行: \"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome\" "
                "--remote-debugging-port=9222  （打开并登录 1688）\n"
                "  3) 重新执行本命令（自动连 9222），或用环境变量 CHROME_CDP_PORT 指定端口")
    return "1688需要登录或人工验证，请保持浏览器登录状态"


def _load_raw(source: str, json_path: str = "") -> dict:
    """返回 1688 原始商品 dict（raw）。优先级：--json > 本地文件 > 网络抓取。"""
    if json_path:
        with open(json_path, encoding="utf-8") as f:
            return json.load(f)
    if os.path.isfile(source):
        with open(source, encoding="utf-8") as f:
            return json.load(f)
    if source.startswith("http://") or source.startswith("https://"):
        return _fetch_1688(source)
    raise ValueError(f"无法识别的商品来源: {source}")


# ---------------- 中间文件生成 ----------------
def build_processed(raw: dict, optimized: dict) -> dict:
    """按约定格式生成 data/processed/product.json 的结构。"""
    sku_list = raw.get("sku_list") or []
    processed_sku = []
    for sku in sku_list:
        processed_sku.append({
            "seller_sku": sku.get("seller_sku", ""),
            "color": sku.get("color", ""),
            "size": sku.get("size", ""),
            "price": sku.get("price"),
            "stock": sku.get("stock"),
            "image_url": sku.get("image_url") or sku.get("image"),
            "barcode": sku.get("barcode", ""),
        })

    return {
        "title_original": optimized.get("title_original", raw.get("title", "")),
        "title_ozon": optimized.get("title_en", ""),
        "title_ozon_ru": optimized.get("title_ru", ""),
        "description": raw.get("description", ""),
        "images": raw.get("images") or [],
        "main_image": raw.get("main_image", ""),
        "sku": processed_sku,
        "price": raw.get("suggested_price") or
                 (str(processed_sku[0]["price"]) if processed_sku and processed_sku[0]["price"] else ""),
        "category": raw.get("category", ""),
        "seo_keywords": optimized.get("seo_keywords", []),
        "source_url": raw.get("source_url", ""),
        "source_product_id": raw.get("source_product_id", ""),
    }


def save_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ---------------- 复用已有上传（不复制上传逻辑） ----------------
def run_upload(product_data) -> dict:
    """调用 run_real.build_pipeline() 复用已有上传链路。

    不复制 /v3/product/import 等上传逻辑，只组装并驱动既有 pipeline。
    """
    import run_real  # 复用 build_pipeline / _write_report
    pipe = run_real.build_pipeline()
    result = pipe.run_product(product_data)
    # 写报告（复用 run_real 的写报告函数）
    report = {
        "generated_at": __import__("datetime").datetime.now().isoformat(),
        "mode": "LIVE",
        "product": {"source_url": product_data.source_url,
                    "source_product_id": product_data.source_product_id},
        "checks": {},
        "request_log": pipe.client.request_log,
        "final_status": result.get("status"),
        "offer_id": result.get("offer_id"),
        "product_id": None,
        "task_id": result.get("task_id"),
        "errors": result.get("errors", []),
    }
    try:
        pl = result.get("steps", {}).get("product_list", {})
        items = pl.get("result", {}).get("items", []) if isinstance(pl, dict) else []
        if items and isinstance(items[0], dict):
            report["product_id"] = items[0].get("product_id")
    except Exception:
        pass
    run_real._write_report(report)
    return result


# ---------------- 主流程 ----------------
def main() -> int:
    ap = argparse.ArgumentParser(description="1688 → Ozon 一键传品")
    ap.add_argument("source", nargs="?", help="1688 链接或本地商品 json 路径")
    ap.add_argument("--json", default="", help="显式指定本地商品 JSON（优先）")
    ap.add_argument("--live", action="store_true",
                    help="真实上传到 Ozon（默认 dry-run，不调 /v3/product/import）")
    ap.add_argument("--dry-run", action="store_true",
                    help="仅采集并生成 data/processed/product.json，不调用 Ozon API、不创建商品（默认行为，加此参数显式声明，与 --live 互斥）")
    ap.add_argument("--process-images", action="store_true",
                    help="启用本地图片处理（下载/白底/居中），默认关")
    ap.add_argument("--out", default=os.path.join(RESULT_DIR, "result.json"),
                    help="结果文件路径")
    args = ap.parse_args()

    # dry-run 显式优先：保证 --dry-run "只生成中间文件，不调 Ozon API、不创建商品"
    if args.dry_run:
        args.live = False

    if not args.source and not args.json:
        print("[FATAL] 缺少商品来源。用法: python3 upload.py \"1688链接|json\" 或 --json 文件")
        return 2

    # 1) 采集 → raw
    try:
        raw = _load_raw(args.source, args.json)
    except Exception as e:
        print(f"[FATAL] 采集失败: {e}")
        return 2

    # 2) 标题优化
    optimizer = TitleOptimizer()
    optimized = optimizer.optimize(raw.get("title", ""))
    print(f"[标题] 中文净化: {optimized.get('title_cleaned_zh')}")
    print(f"[标题] 英文 Ozon: {optimized.get('title_en')}")
    if optimized.get("ru_needs_review"):
        print(f"[标题] 俄文(预留)缺失词: {optimized.get('ru_missing_words')}")

    # 3) 中间文件
    processed = build_processed(raw, optimized)
    processed_path = os.path.join(PROCESSED_DIR, "product.json")
    save_json(processed_path, processed)
    print(f"[中间] 已写入: {processed_path}")

    # 4) 图片处理（可选）
    if args.process_images:
        ip = ImageProcessor()
        try:
            local_main = ip.optimize_main(processed["main_image"] or processed["images"][0])
            print(f"[图片] 主图已优化: {local_main}")
        except Exception as e:
            print(f"[图片] 主图优化失败(非致命): {e}")

    # 5) 上传（dry-run 默认，--live 才真实上传；mock 模式也走 dry-run 即可验证链路）
    result = {
        "status": "DRY_RUN",
        "task_id": None,
        "product_id": None,
        "title": processed.get("title_ozon", ""),
        "images_count": len(processed.get("images", [])),
        "note": "dry-run：未真实上传。加 --live 才调用 Ozon /v3/product/import。",
    }

    if args.live:
        # 构造 ProductData 并复用已有上传链路
        from src.collector.collector import DictCollector
        # 把 processed 补全为 DictCollector 需要的原格式（含 sku_list/source_url）
        raw_for_upload = dict(raw)
        raw_for_upload.setdefault("images", processed["images"])
        raw_for_upload.setdefault("main_image", processed.get("main_image", ""))
        product = DictCollector(raw_for_upload).collect()
        upl = run_upload(product)
        result = {
            "status": upl.get("status", "UNKNOWN"),
            "task_id": upl.get("task_id"),
            "product_id": None,
            "title": processed.get("title_ozon", ""),
            "images_count": len(processed.get("images", [])),
            "offer_id": upl.get("offer_id"),
            "errors": upl.get("errors", []),
        }
        # product_id 从 result 再提取一次（若前面没抓到）
        if not result["product_id"]:
            report_path = os.path.join(BASE, "OZON_REAL_API_TEST_REPORT.md")
            if os.path.exists(report_path):
                with open(report_path, encoding="utf-8") as f:
                    for line in f:
                        m = re.search(r"product\s*:\s*(\d+)", line)
                        if m:
                            result["product_id"] = m.group(1)
                            break

    save_json(args.out, result)
    print(f"\n[结果] {result['status']}")
    print(f"  title      : {result.get('title')}")
    print(f"  images_count: {result.get('images_count')}")
    if result.get("task_id"):
        print(f"  task_id    : {result.get('task_id')}")
    if result.get("product_id"):
        print(f"  product_id : {result.get('product_id')}")
    print(f"  result文件 : {args.out}")
    return 0 if result["status"] in ("IMPORTED", "PROCESSING", "DRY_RUN") else 1


if __name__ == "__main__":
    sys.exit(main())
