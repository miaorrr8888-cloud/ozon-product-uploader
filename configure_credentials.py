#!/usr/bin/env python3
"""本地凭据配置向导（本机终端运行，凭据不经过聊天/日志/报告）。

- 交互式输入 Client-Id 与 Api-Key（Api-Key 用 getpass 隐藏回显）
- 只写入 config/.credentials.json
- 不打印、不写日志/报告/README/SKILL/SOP 任何凭据
- default_warehouse_id 保持为空
"""
from __future__ import annotations

import getpass
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
CRED = os.path.join(BASE, "config", ".credentials.json")


def main():
    print("=== Ozon 凭据配置向导（本机终端，输入不回显）===")
    print("提示: Api-Key 输入时不会显示任何字符（含 *）。")
    print()

    client_id = ""
    while not client_id.strip():
        client_id = input("Client-Id (数字): ").strip()
        if not client_id:
            print("Client-Id 不能为空，请重新输入。")

    api_key = ""
    while not api_key.strip():
        api_key = getpass.getpass("Api-Key: ").strip()
        if not api_key:
            print("Api-Key 不能为空，请重新输入。")

    # 读现有文件保留 default_warehouse_id（若已有），新填值置空
    data = {}
    if os.path.exists(CRED):
        try:
            with open(CRED, encoding="utf-8") as f:
                data = json.load(f) or {}
        except (OSError, json.JSONDecodeError):
            data = {}

    data["client_id"] = client_id
    data["api_key"] = api_key
    data["default_warehouse_id"] = ""

    os.makedirs(os.path.dirname(CRED), exist_ok=True)
    with open(CRED, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(CRED, 0o600)
    except OSError:
        pass

    # 校验：只返回非空布尔，绝不打印值
    d = json.load(open(CRED, encoding="utf-8"))
    if not (d.get("client_id") and d.get("api_key")):
        print("[ERROR] 保存后校验失败（client_id 或 api_key 为空）。")
        sys.exit(3)
    print("\n凭据已保存，未显示凭据内容。")


if __name__ == "__main__":
    main()
