"""MVP 测试：跑通 单SKU + 多SKU 两条全链路（mock 模式）。

用法：python -m tests.test_mvp
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.ozon.pipeline import OzonPipeline
from src.collector.collector import DictCollector

DATA = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "input"))
OUT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "output"))


def load_product(fname: str):
    with open(os.path.join(DATA, fname), encoding="utf-8") as f:
        raw = json.load(f)
    return DictCollector(raw).collect()


def run_case(name: str, product) -> dict:
    print(f"\n===== 测试: {name} =====")
    pipeline = OzonPipeline({"settings_file": "config/settings.json"})
    result = pipeline.run_product(product)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # 落盘
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, f"{name}.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return result


def main():
    cases = {
        "single_sku": load_product("sample_single_sku.json"),
        "multi_sku": load_product("sample_multi_sku.json"),
    }
    results = {}
    for name, product in cases.items():
        results[name] = run_case(name, product)

    print("\n===== 结果汇总 =====")
    for name, r in results.items():
        print(f"{name}: status={r['status']} task_id={r.get('task_id')} "
              f"offer_id={r.get('offer_id')} errors={len(r['errors'])}")

    # 简易断言
    assert results["single_sku"]["status"] in ("IMPORTED", "PROCESSING"), \
        f"single_sku 未成功: {results['single_sku']['status']}"
    assert results["multi_sku"]["status"] in ("IMPORTED", "PROCESSING"), \
        f"multi_sku 未成功: {results['multi_sku']['status']}"
    assert results["multi_sku"]["steps"]["import"]["item_count"] == 4, \
        "多 SKU 商品应生成 4 个 import item"
    print("\n[PASS] 两条链路均跑通，多 SKU 展开 4 项。")


if __name__ == "__main__":
    main()
