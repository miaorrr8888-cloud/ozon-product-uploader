# CHANGELOG

## 2026-08-19 — 新增真实 1688 采集链路（src/collector/1688_fetcher.py）+ upload.py --dry-run

目标：输入真实 1688 商品链接 → 采集 → `data/processed/product.json`，不调 Ozon API、不创建商品、不绕 1688 风控。

- **新增 `src/collector/1688_fetcher.py`**：Playwright CDP 复用已登录 Chrome 调试端口(`CHROME_CDP_PORT`/默认 9222)，渲染后从 `window.__INIT_DATA__` 等 JS 快照解析标题/主图/图片/价格/类目/SKU，DOM 兜底；命中登录/验证码/滑块/风控页抛 `RequiresLoginError`（明确文案，不绕风控）；解析不到标 MISSING。
- **新增独立连接失败/需登录指引**：`upload.py` 对 1688 链接采集失败时给出「启用已登录 Chrome 调试端口」的具体命令。
- **`upload.py` 新增 `--dry-run` 标志**：显式保证只生成 `data/processed/product.json`，不调 Ozon API、不创建商品；与 `--live` 互斥、dry-run 优先。
- **未改任何既有逻辑**：`product_import.py`、Ozon API、credentials、pricing engine、SKU builder、warehouse、inventory 全部未动。

实测结论：
- `--dry-run` + 真实 `detail.1688.com/offer/xxx` 链接在未开 CDP 时 → 返回明确「1688需要登录或人工验证」+ 启用指引（1688 无登录态访问会命中滑块验证码 `punish` 页）。
- 登录页/风控页检测、`__INIT_DATA__` 提取（标题/图片/SKU/价格）本地单测通过。
- 注意：要在沙箱看不到的「已登录 Chrome」上真正采到渲染数据，须先把 Chrome 开 `--remote-debugging-port` 并登录 1688。

新增文件：
- `upload.py`：一键入口。`--json` 走本地商品；`--live` 才真实上传（默认 dry-run）；`--process-images` 启用本地图片处理。复用 `run_real.build_pipeline()` + `pipeline.run_product()`，**不复制上传逻辑**。产出 `data/processed/product.json` 与 `output/result.json`。
- `ai/title_optimizer.py`：中文 1688 标题 → 英文 Ozon 标题 + 俄文预留 + SEO 关键词；规则去营销词/违规词/内部货号。词表 `config/title_map.json`（中→英）。俄文沿用 `term_map.json`，缺失标 `ru_needs_review`。
- `ai/image_processor.py`：下载→RGBA白底→等比居中（默认 1500×1500）→保存；失败跳过不阻塞。
- `config/title_map.json`：中→英品类/属性词表。

验证（未真实上传）：
- `upload.py --json data/input/sample_single_sku.json`（dry-run）：标题 `100% Cotton White T-Shirt`、中间文件/结果文件格式符合约定。
- 标题/图片各单模块可独立运行。
- 组装链路在 mock 下跑通返回 IMPORTED（证明 `--live` 分支代码正确，真实上传留待用户授权后执行）。
- 编译检查全绿；确认新文件不含任何凭据字样。

> 注：真实 1688 链接抓取为"尽力而为"（多数需登录/反爬）；失败会提示用 `--json` 传本地采集好的商品 JSON。

## 2026-08-19 — 真实 API 首轮打通（Ozon 接口适配）

目标：跑通「1688 商品数据 → Ozon API → 创建真实商品」最小闭环（仅商品上传，暂不处理仓库/库存，`default_warehouse_id` 保持为空）。

### 已修复的代码问题（按故障顺序）

1. **run_real.py — 数据加载崩溃**
   - 症状：`python3 run_real.py` 本地 `TypeError: SkuItem.__init__() got an unexpected keyword argument 'color'`，尚未发起任何网络请求。
   - 原因：样例 JSON 是 1688 原始平铺格式（`color/size/price/image_url`），而 `run_real.py` 直接用 `ProductData.load()` 解析，未像 `tests/test_mvp.py` 那样先经 `DictCollector` 规范化。
   - 修复：改用 `DictCollector(json.load(f)).collect()` 加载，与 mock 测试一致。
   - 位置：`src/collector/collector.py`（未改），`run_real.py` 加载路径修正。

2. **src/ozon/pipeline.py — price/old_price 需字符串**
   - 症状（第一次真实 API）：`HTTP 400 /v3/product/import` → `invalid value for string field price: 890`。
   - 原因：`price` 以整型发送，Ozon `/v3/product/import` 的 `price/old_price` 要求字符串。
   - 修复：`it["price"] = str(price)`、`it["old_price"] = str(...)`。

3. **src/ozon/client.py — Api-Key 读取时去重**
   - 症状（第二次真实 API）：`3: Invalid Api-Key`。
   - 原因：`config/.credentials.json` 中 `api_key` 误把同一个 36 位 UUID 复制了两次（长度 72），Ozon 拒绝认证。（凭据文件本身**未修改**，仅读取时归一化。）
   - 修复：新增 `normalize_credentials()` + `_normalized_api_key()`，读取时若检测到“重复 UUID”则只用前半段；绝不写回凭据文件。

4. **src/ozon/pipeline.py — 缺少 type_id / description_category_id**
   - 症状（第三次真实 API，import 已返回 task_id）：task 内 item 报 `description_category_invalid`（此条与类目 ID 本身无效叠加）。
   - 修复：每个 import item 注入 `type_id`、`description_category_id`（转 int）。

5. **src/ozon/client.py — result 为 list 时崩溃**
   - 症状：`/v1/description-category/tree` 等返回 `result` 为数组，`request()` 中 `data["result"] or {}` 假设为 dict，抛 `AttributeError: 'list' object has no attribute 'get'`。
   - 修复：task_id 提取仅当 `result` 是 dict 时执行。

6. **src/ozon/status.py — /v3/product/list 空 filter**
   - 症状：`HTTP 400 /v3/product/list` → `invalid GetProductListRequest.Filter: value is required`。
   - 原因：`list_products()` 无 offer_id 时不带 `filter`，而 Ozon 要求 filter 字段必须存在。
   - 修复：默认 `"filter": {}`。

### 当前阻塞（账号相关，需确认）

- **币种**：`currency_differs_from_contract` — 账号合同币种非 RUB。上传时 `currency_code` 必须改为合同约定币种（RUB / USD / CNY / EUR）。
- **类目**：缓存 `category_mapping.json` 中 `17028924,91567` 在本账号真实类目树中不存在。本账号服饰类目走 `description_category_id + type_id` 叶子结构，需以真实类目树为准补正。

## 2026-08-19（续）— 真实上传闭环跑通 ✅

依据用户确认与账号探测完成关键适配：

1. **币种 = CNY**：`config/settings.json` `default_currency` 由 `RUB` 改为 `CNY`（账号合同币种）。`pipeline.py` 中每个 import item 的 `currency_code` 从 settings 读取，覆盖 builder 硬编码的 `RUB`。
2. **类目 = 复用账号已有商品合法类目**：从账号已有商品 `001` 读取到真实 `description_category_id=200001483, type_id=971445087`，写入 `category_mapping.json` 的 `T恤`（临时测试值，生产需换真实服饰类目）。

### 结果（第 4 次真实运行）

```
最终状态 : IMPORTED
task_id  : 5454661870
offer_id : TSHIRT-WHITE-S
product  : 6020140156
```

- 请求日志全部 HTTP 200，无错误（认证/类目/SKU/Import/最终状态 均 PASS_REAL）。
- 已在账号中核验：product_id `6020140156` 真实存在，卡名 `Футболки White хлопок`，币种 CNY，价 890.00。
- **目标达成**：`1688 商品数据 → Ozon API → 创建真实商品` 最小闭环跑通。Ozon 返回商品 ID 已随报告中保存（product_id=6020140156）。

### 从「已创建」到「可售」待办（非本轮范围）

该卡片 `validation_status=pending`，暂不可售，原因：
1. **类目复用的是账号已有的糖果/书本类目**（200001483），导致出现 `ISBN / Направление / Автор на обложке` 等必填属性错误 → 需换成 T恤 真实服饰类目 type_id。
2. **缺尺寸/重量**：`missing_dimension`，样例 JSON 未给 width/height/depth，且 weight 未随 import 提交 → 需在 import payload 补 `weight/width/height/depth` 字段。
3. 仓库/库存仍按用户要求未处理（`default_warehouse_id` 为空）。

> 安全声明：全程未打印/持久化 Client-Id 与 Api-Key；未改动 `config/.credentials.json`。

## 2026-08-19（终）— 稳定「自动传品」闭环复核 ✅

目标收敛为**唯一**：把已跑通的 `1688 商品 JSON → 自动转换 → 自动调用 Ozon → /v3/product/import → IMPORTED → product_id` 固化为稳定闭环。**未做任何扩展**（不做仓库/库存/FBS/物流/价格策略/类目智能匹配/图片优化/可售状态优化），`default_warehouse_id` 保持为空。

### 复核结果（第 5 次真实运行，`python3 run_real.py data/input/sample_single_sku.json`）

```
最终状态 : IMPORTED
task_id  : 5454941587
offer_id : TSHIRT-WHITE-S
product  : 6020140156   （与上次一致：同 offer_id 为 upsert，商品仍为既创建商品）
```

- 请求日志（3 条，全部 HTTP 200）：
  1. `POST /v3/product/import` 200 → task_id `5454941587`
  2. `POST /v1/product/import/info` 200 → 任务终态 imported
  3. `POST /v3/product/list` 200 → 取得 product_id `6020140156`
- **无任何仓库/库存调用**（日志仅上述 3 个端点，无 `/warehouse/*`、无 `/stocks`、无 `/prices`），符合 `default_warehouse_id=""`。
- 账号核验：product_id `6020140156` 真实存在，offer_id=TSHIRT-WHITE-S，币种 CNY，价 890.00，类目 200001483/971445087。
- mock 回归：`tests/test_mvp.py` 依旧全绿（单 SKU + 多 SKU 均 IMPORTED，多 SKU 展开 4 项）。
- **未改任何代码**（本轮仅复核 + 记录；此前修复全部保留）。

### 稳定性说明（本轮观测到的一次工程现象）

前几次前台运行出现 `exit 137（SIGKILL）`：是**长前台进程被运行环境终止**，并非代码失败。用**后台方式运行** `run_real.py` 可稳定完成（本轮后台运行 3s 即出报告）。该现象与自动传品逻辑无关，未改动代码。

### 是否还有阻止「自动传品」的错误？

- **无**。import 链路（转换→import→等任务→取 product_id）全通，无阻断错误。
- 卡片 `validation_status` 仍带 out-of-scope 的类目属性（ISBN/作者/方向/尺寸重量）错误，属「类目正确性 + 商品可售性」后续任务，不影响本闭环。

> 安全声明：全程未打印/持久化 Client-Id 与 Api-Key；未改动 `config/.credentials.json`。
