# 1688 → Ozon 自动传品 SOP（第一阶段 MVP）

## 目标
将一个真实/样例 1688 商品成功送入 Ozon 创建流程。

## 流程

### 1. 准备
- 确认 Python 3.10+，依赖仅 `requests`
- `config/settings.json`：
  - `mode: "mock"`（无账号测试）或 `"live"`（真实上传）
  - live 需填 `client_id` / `api_key` / `default_warehouse_id`

### 2. 输入
- 样例：`data/input/*.json`（字段见 `normalizer/product_data.py`）
- 真实 1688：第二阶段，需 Playwright CDP 登录采集（当前未实现）

### 3. 采集 → ProductData
- `DictCollector` 把 JSON 转为 `ProductData`（统一中间层）
- 无法获取的字段置 `None`，交 Validator 标记，不虚构

### 4. 校验
- 必填缺失 → `NEEDS_REVIEW`，不自动上传
- 建议复核（barcode/brand/weight）缺失 → 提示但不阻塞

### 5. 类目
- 中文关键词→俄语→`/v1/description-category/tree` 匹配叶子
- confidence `LOW` / 未解析 → `NEEDS_REVIEW`

### 6. 属性
- `/v1/description-category/attribute` 拉类目属性 schema
- 字典属性（`dictionary_id>0`）必须 `/v1/description-category/attribute/values` 查值，禁止手写
- 无品牌→映射 `Нет бренда`（找不到则不强加）

### 7. SKU / 图片 / 价格
- 每个变体独立 item（offer_id 唯一）
- 图片：公网 https URL，去重、主图、限 15 张
- 价格：`PricingEngine`（采购+物流+费率+汇率+利润），配置化

### 8. 上传与状态
- `/v3/product/import` → `task_id`
- `/v1/product/import/info` 轮询至 imported/failed
- 失败解析 code/message/field/attribute_id

### 9. 报告
- `data/output/*.json` 完整链路
- 汇总到 `OZON_MVP_TEST_REPORT.md`

## 安全红线
- 密钥仅存配置，不进代码
- 不绕过验证码/风控/登录
- 不编造品牌/参数/功效
- 不高频请求

## 完成标准（第一阶段）
一个 1688 商品（mock 或真实）成功调用 `/v3/product/import` 拿到 task_id，并轮询到 imported，生成报告。
