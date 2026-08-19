---
name: 1688-to-ozon-uploader
description: 1688 商品自动上传到 Ozon（俄罗斯电商）。采集 1688 商品，整理为统一 ProductData，映射 Ozon 类目/属性，调用 Ozon Seller API 创建商品，查询上传状态并生成报告。
version: 0.1.0
trigger:
  - 1688商品上传到Ozon
  - 传品到Ozon
  - 1688到Ozon
  - Ozon商品创建
---

# 1688 → Ozon 上传 Skill

## 职责
把 1688 商品采集、规范化、映射到 Ozon 类目/属性，通过 Ozon 官方 Seller API 创建商品并跟踪状态。

## 阶段
- **当前：第一阶段 MVP** — mock 模式跑通单商品全链路
- **第二阶段**：真实 Ozon 账号验证 + 真实 1688 采集（Playwright CDP）

## 运行
```bash
python tests/test_mvp.py
```

## 配置
- `config/settings.json`：`mode`（mock/live）、`client_id`、`api_key`、`default_warehouse_id`
- `config/pricing.json`：成本、费率、汇率、利润
- `config/term_map.json`：中文→俄语词表
- 密钥只从配置读取，严禁写死进代码

## 核心原则
1. 官方 API 优先于浏览器自动化
2. 数据缺失标记 `NEEDS_REVIEW`，绝不编造
3. 无品牌不造品牌
4. 不绕过风控/验证码；不高频请求
5. 类目 confidence=LOW 不自动上传

## 关键 API
`/v3/product/import` → `task_id` → `/v1/product/import/info` 轮询 → `/v3/product/info/list` 查状态
