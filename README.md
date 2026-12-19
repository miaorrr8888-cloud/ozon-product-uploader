# 1688 → Ozon 自动传品工具

**做 Ozon 的卖家都懂：一个商品从 1688 搬到 Ozon，要填类目、属性、SKU、价格、图片，手动一个个点，一天上不了几个，还容易填错被驳回。**

这个开源工具把这条链路自动化了：给它一个 1688 商品链接（或商品 JSON），它自动采集、清洗标题、匹配 Ozon 类目和属性、展开 SKU、算好售价、处理图片（白底/居中/去重），最后通过 **Ozon 官方 Seller API** 创建商品并轮询导入状态，生成一份结果报告。

## 3 步用起来

1. **先试跑（不用账号）**：`python3 upload.py --json data/input/sample_single_sku.json` —— 默认 dry-run，只生成预览数据，**不调用 API、不创建商品**，先看字段映射对不对。
2. **填自己的凭据**：把 Ozon Seller 的 `Client-Id` / `Api-Key` 填进本地凭据文件或环境变量（已被 .gitignore 排除，不会上传）。
3. **真实上传**：确认无误后加 `--live`，商品通过官方接口 `/v3/product/import` 创建，导入成功还是失败、卡在哪一步，报告里写得清清楚楚。

## 诚实边界（先说清，免得误会）

- 走的是 **Ozon 官方 API**，不是浏览器模拟点击，不绕验证码、不绕风控；1688 直连采集需要你自己已登录的 Chrome，采集失败会明确报错，不会硬闯。
- 数据缺失时标记 `NEEDS_REVIEW` 让你人工补，**绝不编造**品牌、参数、功效。
- 它负责「传品」这一步，不负责选品、运营、广告；类目映射和定价参数需要按你自己的店铺情况调整，第一次建议先 dry-run 核对再 live。
- 需要 Python 3.10+，默认流程只依赖 `requests` 和 `Pillow`。

## 适合谁

- 正在做 Ozon、靠 1688 拿货、被手动上架耗时间的跨境卖家
- 想批量上架、又怕填错属性被驳回的小团队
- 想学 Ozon Seller API 怎么用的开发者（代码里端点、重试、错误解析都是现成的）

不适合：完全不想碰命令行、指望一键躺赚的人——这个工具省的是重复劳动，判断还得你自己来。

```mermaid
flowchart LR
 A[1688链接] --> B[采集清洗] --> C[类目属性映射] --> D[SKU与定价] --> E[官方API建品] --> F[结果报告]
```

---

# 1688 → Ozon 自动传品 Skill（ozon-product-uploader）

> Ozon seller product upload automation via the official Ozon Seller API.
> Collect a 1688 / JSON product, map it to Ozon categories & attributes, create the product through `/v3/product/import`, and poll its status — with safe **dry-run** and **live** modes.

This repository provides an **Ozon automation skill** (usable standalone as a WorkBuddy / Codex Skill **and** as a **GitHub Action**). It is **not itself a GitHub Marketplace App** — see [Marketplace compatibility](#marketplace-compatibility).

---

## 1. 项目简介

`ozon-product-uploader` 把 1688 商品（或任意符合 `ProductData` 结构的商品 JSON）采集、规范化、映射到 Ozon 类目 / 属性，并通过 Ozon 官方 Seller API 创建商品、轮询导入任务、查询最终状态、生成报告。

设计原则：**官方 API 优先于浏览器自动化**；数据缺失一律标记人工复核，**绝不编造**品牌 / 参数 / 功效；不绕过验证码 / 风控 / 登录保护；不高频请求。

## 2. 核心功能

- 1688 商品采集（Playwright CDP 复用已登录 Chrome；失败明确报错，不绕风控）
- 统一中间层 `ProductData` + 校验（缺失字段进入 `NEEDS_REVIEW`）
- Ozon 类目解析（中文关键词 → 俄语 → 类目树匹配叶子）
- 属性映射（字典属性走 `/v1/description-category/attribute/values`，禁止手写）
- SKU 展开（每个变体独立 `offer_id`）
- 图片处理（下载 / RGBA 白底 / 等比居中 / 去重 / 限 15 张）
- 定价引擎（采购 + 物流 + 费率 + 汇率 + 利润，汇率/币种可配置）
- 商品创建：`/v3/product/import` → `task_id` → `/v1/product/import/info` 轮询 → 状态查询
- **Dry-run**（默认，不调用 API、不创建商品）与 **Live**（真实上传）两种模式

## 3. 工作流程

```
1688 URL / 商品 JSON
  → 采集 (DictCollector / 1688_fetcher)
  → ProductData（统一中间层）
  → 校验 Validator
  → 类目 Category Resolver
  → 属性 Attribute Mapper（字典值）
  → SKU 展开
  → 图片处理
  → 价格 / 库存
  → /v3/product/import          → task_id
  → /v1/product/import/info     （轮询）
  → /v3/product/info/list       （状态查询）
  → 报告
```

入口脚本：

- `upload.py` — 一键入口（默认 dry-run，`--live` 才真实上传）
- `run_real.py` — 真实 API 真机验证入口（强制 live，需凭据）
- `tests/test_mvp.py` — mock 模式跑通单 SKU + 多 SKU 全链路

## 4. 支持的 Ozon API 能力

| 端点 | 模块 | 用途 |
|------|------|------|
| POST `/v1/description-category/tree` | `src/ozon/category.py` | 类目树 |
| POST `/v1/description-category/attribute` | `src/ozon/attributes.py` | 类目属性 schema |
| POST `/v1/description-category/attribute/values` | `src/ozon/dictionary.py` | 字典值 |
| POST `/v3/product/import` | `src/ozon/product_import.py` | 创建 / 更新商品 |
| POST `/v1/product/import/info` | `src/ozon/product_import.py` | 查询导入任务状态 |
| POST `/v1/product/import/prices` | `src/ozon/price_stock.py` | 价格 |
| POST `/v2/products/stocks` | `src/ozon/price_stock.py` | 库存 |
| POST `/v3/product/list` | `src/ozon/status.py` | offer / product id |
| POST `/v3/product/info/list` | `src/ozon/status.py` | 商品状态 / 错误 |

所有请求带 `Client-Id` + `Api-Key` 认证头，内置重试与基础错误解析。**凭据绝不写入日志或报告。**

## 5. 安装方法

要求 Python 3.10+。

```bash
git clone https://github.com/miaorrr8888-cloud/ozon-product-uploader.git
cd ozon-product-uploader
python3 -m venv .venv && source .venv/bin/activate   # 可选
pip install -r requirements.txt
```

`requirements.txt` 仅含 `requests` 与 `Pillow`。仅当你要做 **live 1688 直连采集** 时才需要额外 `pip install playwright`（默认 JSON 流程与 GitHub Action 不需要）。

## 6. 配置方法

配置读取优先级：**独立凭据文件 `config/.credentials.json`** > **环境变量** > `config/settings.json`（仅占位，凭据字段留空）。

1. 复制示例凭据文件并填写（也可只用环境变量，见下）：

   ```bash
   cp config/.credentials.example.json config/.credentials.json
   # 编辑 config/.credentials.json，填入 client_id / api_key
   # 或用交互向导：python3 configure_credentials.py
   ```

2. `config/settings.json` 关键字段：

   | 字段 | 说明 |
   |------|------|
   | `mode` | `mock`（默认，不联网）或 `live`（真实上传） |
   | `base_url` | Ozon API 基址，默认 `https://api-seller.ozon.ru` |
   | `default_currency` | 目标币种，需与 Ozon 合同币种一致（RUB / USD / CNY / EUR） |
   | `default_warehouse_id` | 默认仓库 ID（详见 §11） |
   | `category_mapping_file` / `pricing_file` | 类目映射 / 定价配置路径 |

> 安全约定：`config/.credentials.json` 已被 `.gitignore` 排除，**不会入库**。切勿把真实凭据写进代码、README、SKILL 或日志。

## 7. 环境变量

| 变量 | 用途 |
|------|------|
| `OZON_CLIENT_ID` | Ozon Seller `Client-Id`（live 模式必需） |
| `OZON_API_KEY` | Ozon Seller `Api-Key`（live 模式必需） |
| `OZON_WAREHOUSE_ID` | 默认仓库 ID（覆盖 `settings.default_warehouse_id`） |
| `OZON_CRED_FILE` | 凭据 JSON 文件路径（替代上面的两个变量） |
| `PLAYWRIGHT_PYTHON` | 带 Playwright 的解释器路径（live 1688 采集） |
| `CHROME_CDP_PORT` | 已登录 Chrome 的调试端口（默认 9222，live 1688 采集） |

示例（从 `.env.example` 复制后填写）：

```bash
export OZON_CLIENT_ID="your-client-id"
export OZON_API_KEY="your-api-key"
export OZON_WAREHOUSE_ID="your-warehouse-id"
```

## 8. 使用方法

```bash
# 用仓库自带样例商品 JSON 做一次 dry-run（默认，不调 API、不创建商品）
python3 upload.py --json data/input/sample_single_sku.json

# 显式声明 dry-run
python3 upload.py --json data/input/sample_single_sku.json --dry-run

# 真实上传到 Ozon（需先配置凭据，会调用 /v3/product/import）
python3 upload.py --json data/input/sample_single_sku.json --live

# 启用本地图片处理（下载 / 白底 / 居中，可选）
python3 upload.py --json data/input/sample_single_sku.json --process-images
```

`upload.py` 也可直接吃一个 1688 链接（需已登录 Chrome 的 CDP 端口，见 §13）：

```bash
python3 upload.py "https://detail.1688.com/offer/xxxx.html" --dry-run
```

## 9. Dry Run

默认即 dry-run：只做采集 → 标题优化 → 生成 `data/processed/product.json` 与 `output/result.json`（status=`DRY_RUN`），**绝不调用 Ozon API、不创建商品**。`--dry-run` 与 `--live` 互斥，dry-run 优先。

mock 模式（`settings.json` 的 `mode: "mock"`）还会跑通整条映射链路（类目 / 属性 / SKU / 定价）并产出与真实响应结构一致的 payload，用于离线验证字段映射是否正确，不发起任何网络请求。

## 10. Live 模式

仅当显式 `--live`（或 `run_real.py`）且已配置 `OZON_CLIENT_ID` / `OZON_API_KEY` 时，才会真实调用 Ozon Seller API 创建商品。缺少凭据时客户端会直接报 `AUTH_MISSING` 并中止，不会上传。

```bash
python3 run_real.py data/input/sample_single_sku.json   # 强制 live，单商品真机验证
```

live 结果写入 `OZON_REAL_API_TEST_REPORT.md`（该文件已被 `.gitignore` 排除，不会入库；报告中**不含任何凭据**）。

## 11. Warehouse ID 配置

`warehouse_id` 决定商品上传后绑定哪个仓库。读取优先级：

1. 环境变量 `OZON_WAREHOUSE_ID`
2. `config/settings.json` 的 `default_warehouse_id`

若两者都为空，pipeline 会在结果里明确给出 warning（商品已创建但不可售，须配置仓库后经 `/v2/products/stocks` 设置库存），**不会假装成功**。仓库 ID 为账号私有数据，请从 Ozon Seller Center 获取，不要硬编码进代码或提交。

## 12. 商品数据映射

输入商品 JSON 经 `DictCollector` 规范化为统一 `ProductData`（`src/normalizer/product_data.py`），再映射为 Ozon `/v3/product/import` 的 item：

- `title` → 统一标题（中文营销词 / 违规词清洗 → 英文，俄文词表命中则俄文，缺失标 `NEEDS_REVIEW`）
- `sku_list[].price` / `purchase_price` → 定价引擎 → `price` / `old_price`（字符串，2 位小数，币种 = 合同币种）
- `attributes` → 属性映射（字典属性查值，无品牌映射 `Нет бренда`）
- `images` / `main_image` → 图片（去重、主图、限 15 张，公网 https URL）
- `weight_g` / `length_mm` / `width_mm` / `height_mm` → 物理属性（缺失留空，由校验标记复核）
- 每个 SKU 展开为独立 item，`offer_id` 唯一

样例字段见 `data/input/sample_single_sku.json` 与 `sample_multi_sku.json`。

## 13. 图片处理

- 默认：直接使用商品 JSON 中的公网图片 URL（便于 API 直接拉取）。
- `--process-images`：下载 → RGBA 白底 → 等比居中（默认 1500×1500）→ 保存，失败跳过不阻塞。
- live 1688 直连采集需已登录 Chrome 的调试端口：

  ```bash
  # 一次性：完全退出 Chrome，以调试端口重启并登录 1688
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222
  # 然后运行采集（自动连 9222，或设 CHROME_CDP_PORT）
  python3 upload.py "https://detail.1688.com/offer/xxxx.html" --dry-run
  ```

  命中登录 / 验证码 / 滑块 / 风控页会返回明确错误，不做验证码识别或匿名代理绕过。

## 14. SKU / offer 处理

- 每个变体（颜色 / 尺寸）展开为独立 `offer_id` 的 item。
- `offer_id` 建议稳定且唯一（如 `TSHIRT-WHITE-S`），便于后续库存 / 状态对齐。
- 价格为空 / 0 / 过低（`PricingError`）的 SKU 会被拦截，**不进入上传**，但其余 SKU 不受影响。
- 全部 SKU 价格无效 → 整个商品进入 `NEEDS_REVIEW`，不假装成功。

## 15. 错误处理

- 客户端层：`OzonApiError`（code / message / field / attribute_id / suggested_fix），网络层带重试与退避。
- 校验层：必填缺失 → `NEEDS_REVIEW`；建议字段（barcode / brand / weight）缺失 → 提示但不阻塞。
- 类目层：confidence=`LOW` 或未解析 → `NEEDS_REVIEW`，不自动硬传。
- 导入层：`/v1/product/import/info` 轮询至 `imported` / `failed`；失败项解析 code / message / field / attribute_id。
- 所有错误信息**不含凭据**；报告与日志只记录 endpoint / HTTP 状态 / task_id / 状态。

## 16. 安全说明

- 凭据仅从 `config/.credentials.json`、环境变量或 `OZON_CRED_FILE` 读取，**绝不写死进代码**。
- `config/.credentials.json`、`*.credentials*.json`、`.env`、生成的 `OZON_*.md` 报告、运行输出均被 `.gitignore` 排除。
- 本项目仓库**不包含任何真实 `Client-Id` / `Api-Key` / `warehouse_id` / 店铺信息**。
- 默认 dry-run / mock，克隆即用、零风险。
- 不绕过验证码 / 风控 / 登录；不高频请求；不虚构品牌 / 参数 / 功效。

## 17. 项目限制

- 当前为**第一阶段 MVP**：商品上传跑通，仓库 / 库存仅做 warning 级提示（不在传品时自动设置库存）。
- 真实上传前必须确认：① `default_currency` 与 Ozon 合同币种一致；② `config/category_mapping.json` 的类目 ID 与账号真实类目树一致。
- 俄语标题为预留能力，词表未命中时回退英文并标 `NEEDS_REVIEW`。
- live 1688 直连采集为“尽力而为”，多数场景需已登录 Chrome，失败请改用 `--json` 传本地商品 JSON。

## 18. 已知问题

- 首次真实调用常见两类需按账号补正的问题：
  1. **合同币种**：`default_currency` 须等于 Ozon 合同约定币种，否则报 `currency_differs_from_contract`。
  2. **类目 ID**：`category_mapping.json` 的 `externalCategoryId`（`<description_category_id>,<type_id>`）须与本账号真实类目树一致。
- `api_key` 历史上有“同一 UUID 复制两次”导致 `Invalid Api-Key` 的情况，客户端在读取时已做去重归一化（不回写凭据文件）。

## 19. 示例

```bash
# 1) mock 模式跑通单 SKU + 多 SKU 全链路（无需账号）
python tests/test_mvp.py

# 2) 用样例 JSON 做一次 dry-run
python3 upload.py --json data/input/sample_single_sku.json --dry-run

# 3) 真实上传（先配置凭据）
export OZON_CLIENT_ID="..." OZON_API_KEY="..." OZON_WAREHOUSE_ID="..."
python3 upload.py --json data/input/sample_single_sku.json --live
```

作为 **GitHub Action**（见 `action.yml`）：

```yaml
- uses: miaorrr8888-cloud/ozon-product-uploader@v1
  with:
    product_json: data/input/sample_single_sku.json
    live: 'true'          # 真实上传；省略则 dry-run
  env:
    OZON_CLIENT_ID: ${{ secrets.OZON_CLIENT_ID }}
    OZON_API_KEY: ${{ secrets.OZON_API_KEY }}
    OZON_WAREHOUSE_ID: ${{ secrets.OZON_WAREHOUSE_ID }}
```

## 20. License

[MIT](./LICENSE) © 2026 miaorrr8888-cloud

---

## Marketplace compatibility

This project can be used **both** as:

- a **standalone WorkBuddy / Codex Skill** (`SKILL.md`), and
- a **GitHub Action** (Docker container action, `action.yml` at repo root + `Dockerfile` + `action_entrypoint.sh` + example workflow in `.github/workflows/ozon-upload.yml`).

It is **not itself a GitHub Marketplace App**. Listing the Action on GitHub Marketplace requires a manual step on the GitHub website (publish a release from the repo's Marketplace tab). See the final handoff notes for what is automated vs. what you must click.

## 目录结构

```
ozon-product-uploader/
├── SKILL.md / README.md / SOP.md / CHANGELOG.md / LICENSE
├── action.yml / Dockerfile / action_entrypoint.sh     # GitHub Action wrapper
├── requirements.txt / .env.example
├── config/          settings.json / pricing.json / category_mapping.json / term_map.json / title_map.json
│                   （.credentials.example.json 为示例；真实凭据 .credentials.json 不入库）
├── src/             collector / normalizer / validator / category / attributes /
│                   translator / images / sku / pricing / ozon（client/category/attributes/
│                   dictionary/product_import/price_stock/status/pipeline）
├── ai/              title_optimizer / image_processor（本地规则引擎，零额外依赖）
├── data/input/      样例商品 JSON
├── tests/            test_mvp.py
└── .github/workflows/ozon-upload.yml
```
