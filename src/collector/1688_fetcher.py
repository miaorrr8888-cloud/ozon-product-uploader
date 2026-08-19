"""1688 商品详情页采集器（Playwright CDP，复用已登录 Chrome 登录态）。

本模块专注「真实 1688 商品链接 → 结构化 raw dict」的采集，产出与
upload.py 的 `build_processed()` / `DictCollector` 兼容的原始字段。

接入登录态（推荐，真实复用浏览器登录 cookie）：
    1. 先用已登录 1688 的 Chrome 启动调试端口：
       "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
           --remote-debugging-port=9222 --user-data-dir="$HOME/Library/Application Support/Google/Chrome"
       （若 Chrome 已在运行，先完全退出再用上面的命令重启）
    2. 采集时给本模块传 cdp_port（默认 9222），Playwright connect_over_cdp
       直连这个已登录实例，读取渲染后的商品数据。

风控边界（坚决不绕）：
    - 若落地到 1688 登录页 / 验证码 / 滑块 / 风控页，立即抛 RequiresLoginError，
      文案固定为「1688需要登录或人工验证，请保持浏览器登录状态」。
    - 不做验证码识别、不模拟破解登录、不使用匿名代理绕过。

解析策略（优先 JS 上下文快照，DOM 兜底）：
    - 页面渲染后从 window.__INIT_DATA__（或其衍生全局 key）提取标题/主图/SKU/价格/属性。
    - 取不到时按 1688 详情页 DOM 特征兜底。
    - 解析不到的字段一律标记 MISSING/NEEDS_REVIEW，绝不虚构。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

# Ozon 上传链路需要「图片公网 URL 数组 + price 区间 + sku_list」。
# 采集结果格式（字段名与 DictCollector/build_processed 兼容）：
#   {
#     "title": str,
#     "main_image": str,          # 第一张主图 URL
#     "images": [str, ...],       # 全部图片 URL（去重）
#     "description": str,         # 纯文本描述（MISSING 占位）
#     "price": str,               # 价格区间文本 "12.50-15.00"
#     "category": str,            # 类目（MISSING 占位，Ozon 侧另配类目树）
#     "sku_list": [ {               # 与 DictCollector.sku 兼容
#           "seller_sku": str, "color": str, "size": str,
#           "price": float|None, "stock": int|None,
#           "image_url": str|"", "barcode": str|"" } ... ],
#     "attributes": {...} or {},
#     "source_url": url,
#     "source_product_id": str|"",
#     "currency": "CNY",
#   }


class FetcherError(Exception):
    """采集通用错误。"""


class RequiresLoginError(FetcherError):
    """1688 需登录/人工验证，阻止采集（明确错误，不绕过）。"""


# ---------------- 页面类型检测 ----------------
_LOGIN_HOSTS = ("login.1688.com", "passport.1688.com", "login.taobao.com")
_LOGIN_MARKERS = ("验证码", "滑块验证", "安全验证", "请登录", "扫码登录",
                  "账户登录", "淘宝登录", "登录后才能查看")
_RISK_HOSTS = ("login.1688.com",)
_RISK_URL_MARKERS = ("/login", "/passport", "security", "verify", "captcha", "risk")


def _classify_and_block(url: str, html_text: str, title: str = "") -> Optional[str]:
    """返回错误信息（若命中登录/验证码/风控）；否则返回 None。"""
    u = (url or "").lower()
    host = u.split("//")[-1].split("/")[0] if "//" in u else ""
    t = (title or "")
    # 1) 落地到登录/护照域名
    if any(h == host for h in _LOGIN_HOSTS):
        return "1688需要登录或人工验证，请保持浏览器登录状态"
    # 2) URL 含风控路径
    if any(m in u for m in _RISK_URL_MARKERS) and "detail.1688.com" not in u:
        return "1688需要登录或人工验证，请保持浏览器登录状态"
    # 3) 页面内容命中登录/验证码/风控特征
    text = (html_text or "")
    if host != "" and "detail.1688.com" not in u:
        if any(m in text for m in _LOGIN_MARKERS):
            return "1688需要登录或人工验证，请保持浏览器登录状态"
    if any(m in t for m in _LOGIN_MARKERS):
        return "1688需要登录或人工验证，请保持浏览器登录状态"
    return None


# ---------------- 数据快照提取 ----------------
_DETAIL_GLOBALS = ("__INIT_DATA__", "__INIT_DATA", "__INITDATA",
                   "__APP_DATA__", "__NEXT_SSR_DATA__", "__PAGE_DATA__",
                   "__ICODATA__", "icobarData", "__ISSUE_DATA__")


def _find_product_like(root: Any) -> Optional[Dict]:
    """从任意 JSON 结点里递归找「最像 1688 商品数据」的 dict。"""
    found: List[Dict] = []

    def walk(node):
        if isinstance(node, dict):
            keys = set(node.keys())
            # 商品详情特征：含 offerId / skuModel / imageList / offerTitle 等
            if any(k for k in keys if k in (
                    "offerId", "offer_id", "skuModel", "imageList",
                    "offerTitle", "productId", "product_id",
                    "productFeatures", "priceRange", "unitPrice")):
                found.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(root)
    if not found:
        return None
    # 取含最多关键字段者（近似最佳命中）
    def score(n: Dict):
        ks = set(n.keys())
        kf = ("offerId", "skuModel", "imageList", "offerTitle", "priceRange")
        return sum(1 for k in kf if k in ks) * 10 + len(ks)
    return max(found, key=score)


def _extract_title(root: Any, dom_title: str = "") -> str:
    n = _find_product_like(root)
    for key in ("offerTitle", "title", "subject", "name"):
        v = _get(n, key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return dom_title.strip()


def _collect_images(root: Any, first_img: str = "") -> List[str]:
    imgs: List[str] = []
    n = _find_product_like(root)
    # skuModel.imageList / skuModel.images
    sku_model = _get(n, "skuModel") if n else None
    if isinstance(sku_model, dict):
        for k in ("imageList", "images", "skuImg", "picModels"):
            v = sku_model.get(k)
            if isinstance(v, list):
                for it in v:
                    url = _img_of(it)
                    if url:
                        imgs.append(url)
    # 顶层 imageList / images / offerImage
    if n:
        for k in ("imageList", "images", "offerImage", "picList"):
            v = n.get(k)
            if isinstance(v, list):
                for it in v:
                    url = _img_of(it)
                    if url:
                        imgs.append(url)
    if first_img and first_img not in imgs:
        imgs.insert(0, first_img)
    # 去重保序
    seen, out = set(), []
    for u in imgs:
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _img_of(it: Any) -> Optional[str]:
    """从图片条目（dict 或 str）取 URL。"""
    if isinstance(it, str) and it.startswith("http"):
        return it
    if isinstance(it, dict):
        for k in ("fullPathImageURI", "imageURI", "url", "src", "picUrl",
                  "imageUrl", "value"):
            v = it.get(k)
            if isinstance(v, str) and v.startswith("//"):
                return "https:" + v
            if isinstance(v, str) and v.startswith("http"):
                return v
    return None


def _collect_skus(root: Any) -> List[Dict]:
    """从 skuModel 提取 sku_list（兼容 DictCollector.sku）。"""
    skus: List[Dict] = []
    n = _find_product_like(root)
    sku_model = _get(n, "skuModel", "ppSkuModel") if n else None
    if not isinstance(sku_model, dict):
        # 尝试 skuModelList / skus
        for k in ("skus", "skuList", "productList"):
            v = _get(n, k) if n else None
            if isinstance(v, list):
                for it in v:
                    s = _sku_from_item(it)
                    if s.get("seller_sku") or s.get("barcode"):
                        skus.append(s)
        return skus
    # 经典 skuModel._skuInfos
    info = sku_model.get("_skuInfos") or sku_model.get("skuInfos") or []
    if isinstance(info, list):
        for it in info:
            s = {}
            if isinstance(it, dict):
                s["seller_sku"] = str(it.get("skuId") or it.get("skuIdStr") or "")
                s["price"] = _num(it.get("price") or it.get("salePrice") or it.get("promotionPrice"))
                s["stock"] = _int(it.get("amountOnSale") or it.get("quantity") or it.get("stock"))
                s["barcode"] = str(it.get("barcode") or it.get("ean") or "")
                s["image_url"] = _img_of(it.get("imgs")) or ""
                # 规格
                attrs = it.get("specAttrs") or it.get("skuAttributes") or it.get("spec")
                color, size = _split_attrs(attrs)
                s["color"] = color
                s["size"] = size
            if s.get("seller_sku") or s.get("price") is not None or s.get("stock") is not None:
                skus.append(s)
    return skus


def _split_attrs(attrs: Any) -> tuple:
    color, size = "", ""
    if isinstance(attrs, dict):
        color = str(attrs.get("颜色") or attrs.get("color") or "")
        size = str(attrs.get("尺码") or attrs.get("size") or attrs.get("规格") or "")
    elif isinstance(attrs, list):
        for a in attrs:
            if not isinstance(a, dict):
                continue
            name = str(a.get("name") or a.get("attrName") or "")
            val = str(a.get("value") or a.get("attrValue") or "")
            if "颜色" in name or "color" in name.lower():
                color = val
            elif ("尺码" in name or "规格" in name or
                  "size" in name.lower() or "spec" in name.lower()):
                size = val
    elif isinstance(attrs, str):
        # 形如 "颜色:红色;尺码:XL"
        for part in re.split(r"[;；]", attrs):
            mm = re.match(r"^\s*(颜色|色)([:：])\s*(.+)$", part)
            if mm:
                color = mm.group(3).strip()
                continue
            mm = re.match(r"^\s*(尺码|规格|尺寸)([:：])\s*(.+)$", part)
            if mm:
                size = mm.group(3).strip()
    return color, size


def _sku_from_item(it: Any) -> Dict:
    s = {"seller_sku": "", "color": "", "size": "",
         "price": None, "stock": None, "image_url": "", "barcode": ""}
    if not isinstance(it, dict):
        return s
    s["seller_sku"] = str(it.get("skuId") or it.get("sellerSku") or it.get("sku") or "")
    s["price"] = _num(it.get("price") or it.get("salePrice"))
    s["stock"] = _int(it.get("stock") or it.get("quantity"))
    s["image_url"] = _img_of(it) or ""
    color, size = _split_attrs(it.get("attrs") or it.get("spec") or it.get("attributes"))
    s["color"], s["size"] = color, size
    return s


def _collect_price(root: Any) -> str:
    n = _find_product_like(root)
    price_node = _get(n, "price", "priceRange", "offerPrice",
                      "priceRangeDown", "priceRangeUp") if n else None
    if isinstance(price_node, (list, tuple)) and len(price_node) >= 2:
        lo, hi = _num(price_node[0]), _num(price_node[1])
        if lo is not None and hi is not None and lo != hi:
            return f"{lo}-{hi}"
        if lo is not None:
            return str(lo)
    for k in ("priceText", "priceRangeText", "priceRangeStr"):
        v = _get(n, k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _collect_attributes(root: Any) -> Dict:
    n = _find_product_like(root)
    attrs = {}
    if n:
        for k in ("productFeatures", "attributes", "attrModels", "specModel"):
            v = n.get(k)
            if isinstance(v, (dict, list)):
                attrs[k] = v
    return attrs


# ---------------- DOM 兜底解析 ----------------
def _dom_fallback(page) -> None:
    """页面 JS 快照取不到时，用 1688 详情页 DOM 特征兜底注入到页面 window.__FETCHED__。

    适配新版 Ant Design 结构：
      - 标题   → document.title（去掉「 - 阿里巴巴」后缀），新版 h1 是公司名不可用。
      - 主图   → img[src*="cbu01.alicdn.com/img/ibank"]（优先）或 img.ant-image-img；
                 过滤 svg / tps 占位图 / logo。
      - 价格   → .od-price-container / .price-component.onhand-price，"券后 ¥ 1.99" 清洗为 1.99。
      - SKU    → 规格选择 .module-od-sku-selection .feature-item。
      - 详情   → 通用详情容器。
    """
    page.evaluate(r"""() => {
      const out = { title:'', first_img:'', images:[], price:'', skus:[], desc:'' };
      const CLEAN_TITLE = (s) => (s || '')
          .replace(/\s*-?\s*阿里巴巴.*$/, '')
          .replace(/\s*\-?\d+[pP]?(\d+)?\s*$/, '')
          .trim();

      // 1) 标题：document.title，去掉「 - 阿里巴巴」后缀；绕过公司名 h1
      const dt = document.title;
      if (dt) out.title = CLEAN_TITLE(dt);

      // 2) 主图：优先 ibank 商品图，其次 ant-image-img；过滤占位 svg
      const bad = (u) => !u || /\.svg|tps-\d|15x14|logo|common\/img/i.test(u);
      const imgs = [];
      const push = (u) => { u = u || ''; u = u.startsWith('//') ? 'https:' + u : u;
          if (u && !bad(u) && !imgs.includes(u)) imgs.push(u); };
      document.querySelectorAll('img[src*="cbu01.alicdn.com/img/ibank"], img.ant-image-img, img.preview-img')
          .forEach((im) => {
              const src = im.getAttribute('src') || im.getAttribute('data-src') || im.src || '';
              if (src) push(src);
          });
      // 若上述没抓到，回退到任意 alicdn 商品图
      if (!imgs.length) {
          document.querySelectorAll('img[src*="alicdn.com"], img[data-src*="alicdn.com"]')
              .forEach((im) => {
                  const src = im.getAttribute('src') || im.getAttribute('data-src') || im.src || '';
                  if (src) push(src);
              });
      }
      if (imgs.length) { out.images = imgs; out.first_img = imgs[0]; }

      // 3) 价格：券后价 .onhand-price .price-info 取 currency 拼接（如 ¥1.99 → 1.99）
      const priceEl = document.querySelector('.price-component.onhand-price .price-info');
      if (priceEl) {
          out.price = (priceEl.innerText || '').replace(/[^\d.\-]/g, '').trim();
      }
      if (!out.price) {
          const p0 = document.querySelector('.od-price-container .price-info');
          if (p0) out.price = (p0.innerText || '').replace(/[^\d.\-]/g, '').trim();
      }
      if (!out.price) {
          const p2 = document.querySelector('.onsale-price, .price-text, .offer-price');
          if (p2) out.price = (p2.innerText || '').replace(/[^\d.\-]/g, '').trim();
      }

      // 4) SKU：Ad Design 规格选择 .module-od-sku-selection .feature-item
      //    每个 feature-item = 一个属性（颜色/尺码），选项为 .sku-filter-button 或 .expand-view-item
      const skus = [];
      document.querySelectorAll('.module-od-sku-selection .feature-item').forEach((fi) => {
          const labelEl = fi.querySelector('.feature-item-label h3');
          const label = labelEl ? (labelEl.innerText || '').trim() : '';
          const pick = (opt) => {
              const name = (opt.querySelector('.label-name') || opt.querySelector('.item-label') || {}).innerText || '';
              const price = (opt.querySelector('.item-price-stock') || {}).innerText || '';
              const v = (opt.querySelector('.item-label') || {}).innerText || '';
              const p = price.replace(/[^\d.\-]/g, '').trim();
              const t = (label + ':' + (name || v)).trim();
              if (t && t !== ':' && !skus.includes(t)) skus.push({ name: (name||v).trim(), label, price: p });
          };
          fi.querySelectorAll('.sku-filter-button, .expand-view-item').forEach(pick);
      });
      if (skus.length) out.skus = skus;

      // 5) 详情描述
      const descEl = document.querySelector('.detail-desc, .pc-detail-desc, #description, .desc-content, .obj-content');
      if (descEl) out.desc = (descEl.innerText || '').trim().slice(0, 2000);

      window.__FETCHED__ = out;
    }""")


def _dom_read_result(page) -> Dict:
    try:
        return page.evaluate("() => window.__FETCHED__ || {}")
    except Exception:
        return {}


def _num(x: Any) -> Optional[float]:
    if x is None:
        return None
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        m = re.search(r"\d+(\.\d+)?", x.replace(",", ""))
        return float(m.group(0)) if m else None
    if isinstance(x, (list, tuple)) and x:
        return _num(x[0])
    return None


def _int(x: Any) -> Optional[int]:
    f = _num(x)
    return int(f) if f is not None else None


def _get(node: Optional[Dict], *keys) -> Any:
    if not isinstance(node, dict):
        return None
    for k in keys:
        if k in node and node[k] is not None:
            return node[k]
    return None


# ---------------- 主入口 ----------------
def build_skus_to_list(price: str) -> List[Dict]:
    """价格区间文本 → 每条 SKU 的归属（供 build_processed 使用）。"""
    lo = None
    m = re.match(r"^(\d+(?:\.\d+)?)", price)
    if m:
        lo = float(m.group(1))
    return lo


def fetch_1688(url: str, cdp_port: Optional[int] = None,
                timeout_ms: int = 30000) -> Dict:
    """采集 1688 商品详情。返回兼容 build_processed / DictCollector 的 raw dict。

    覆盖边界：
      - 必须能 CDP 连接已登录 Chrome（cdp_port，默认取环境变量或 9222）。
      - 命中登录/验证码/风控 → 抛 RequiresLoginError。
      - 解析不到的字段标 MISSING / 空。
    """
    cdp_port = cdp_port or int(os.environ.get("CHROME_CDP_PORT", "9222"))
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = None
        try:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
        except Exception as e:
            raise FetcherError(
                f"无法连接已登录的 Chrome (http://127.0.0.1:{cdp_port})：{e}。"
                "请先用带 --remote-debugging-port=9222 的 Chrome 打开并登录 1688。"
            )
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.new_page()
        page.set_default_timeout(15000)
        try:
            page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        except Exception:
            # 网络/加载异常继续，仍尝试读渲染数据
            pass
        # 等待渲染
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        time.sleep(1.2)

        # 快照检测：登录/验证码/风控
        try:
            final_url = page.url
            page_title = page.title()
        except Exception:
            final_url, page_title = url, ""
        try:
            html_text = page.content()
        except Exception:
            html_text = ""

        err = _classify_and_block(final_url, html_text, page_title)
        if err:
            page.close()
            raise RequiresLoginError(err)

        # DOM 兜底（新版页面统一先取，供 JS 快照交叉校验与兜底）
        dom = {}
        try:
            _dom_fallback(page)
            dom = _dom_read_result(page)
        except Exception:
            dom = {}

        # 保留经典 JS 全局快照来源（老版页面仍可用）
        page_data = None
        for g in _DETAIL_GLOBALS:
            try:
                val = page.evaluate(f"() => window[{json.dumps(g)}]")
                if val:
                    page_data = val
                    break
            except Exception:
                continue
        # 旧版无 INIT_DATA 时才走全局 key 兜底；新版 DOM 已可信则由校验决定取舍
        if page_data is None and not (dom.get("title") or dom.get("images")):
            try:
                page_data = page.evaluate(
                    "() => { let best=null; let bsc=0;"
                    "for (const k in window){ if(!k) continue;"
                    "  const v=window[k]; if(v && typeof v==='object' && !Array.isArray(v) && !(v instanceof Element)){"
                    "    const s=JSON.stringify(v); if(s && s.length>200 && s.includes('offerId')){"
                    "      best=v; break;} } } return best; }")
            except Exception:
                page_data = None

        def _looks_like_company(t: str) -> bool:
            return bool(re.search(r"(有限公司|有限责任公司|厂$|公司|贸易|商行|经营部)", t or ""))

        # 标题：DOM(document.title, 去" - 阿里巴巴") 优先；JS 快照命中的若是公司名则丢弃
        dom_title = dom.get("title") or ""
        title = dom_title
        if not title and page_data is not None:
            js_title = _extract_title(page_data, "")
            if js_title and not _looks_like_company(js_title):
                title = js_title
        if not title:
            title = page_title

        # 图片：优先 DOM 商品图；JS 快照有且 DOM 无商品图时用 JS；过滤占位
        def _bad_img(u):
            return not u or re.search(r"\.svg|tps-\d|15x14|logo|common/img", u) is not None
        dom_images = list(dict.fromkeys(u for u in dom.get("images", []) if not _bad_img(u)))
        images = dom_images
        if not images and page_data is not None:
            images = _collect_images(page_data, dom.get("first_img", ""))
        images = [u for u in images if not _bad_img(u)]
        # 去重保序
        _s, _o = set(), []
        for u in images:
            if u not in _s:
                _s.add(u); _o.append(u)
        images = _o

        # SKU：优先 DOM(规格选择 .feature-item)；JS 快照有且 DOM 无时用 JS
        skus = []
        dom_skus = dom.get("skus") or []
        if dom_skus:
            # dom_skus 为 [{name,label,price}] 结构
            for idx, s in enumerate(dom_skus):
                if isinstance(s, dict):
                    name = str(s.get("name") or "").strip()
                    label = str(s.get("label") or "").strip()
                    p = _num(s.get("price"))
                    attr_key = name or f"attr{idx+1}"
                    if "颜色" in label or "color" in label.lower():
                        color, size = name, ""
                    elif "尺码" in label or "规格" in label or "size" in label.lower():
                        color, size = "", name
                    else:
                        color, size = "", name
                    skus.append({
                        "seller_sku": f"{attr_key}_{idx}", "color": color, "size": size,
                        "price": p, "stock": None, "image_url": "", "barcode": ""})
                else:
                    sh = str(s)
                    skus.append({"seller_sku": f"sk|{idx}|{sh}", "color": sh, "size": "",
                                 "price": None, "stock": None, "image_url": "", "barcode": ""})
        if not skus and page_data is not None:
            skus = _collect_skus(page_data)

        # 价格：优先 DOM(.od-price-container / onhand-price)；JS 取不到再用
        price = dom.get("price", "")
        if not price and page_data is not None:
            price = _collect_price(page_data)

        attrs = {}
        if page_data is not None:
            attrs = _collect_attributes(page_data)

        page.close()

        product_id = ""
        if page_data is not None:
            n = _find_product_like(page_data)
            pid = _get(n, "offerId", "offer_id", "productId")
            if pid is not None:
                product_id = str(pid)

        # ---------------- 数据质量检查：关键字段确实、否则判定采集失败 ----------------
        quality_ok = True
        problems = []
        if not title or _looks_like_company(title):
            quality_ok = False
            problems.append("商品标题未采集到或命中公司名")
        if not images:
            quality_ok = False
            problems.append("商品图片为空")
        if not price:
            quality_ok = False
            problems.append("商品价格为空")
        if not quality_ok:
            raise FetcherError("1688采集失败（数据质量检查未通过）：" + "；".join(problems))

        return {
            "title": title,
            "main_image": images[0],
            "images": images,
            "description": dom.get("desc") or "MISSING_DESCRIPTION",
            "price": price,
            "category": "",  # 类目由 Ozon 侧类目树另配，这里标空
            "sku_list": skus,
            "attributes": attrs,
            "source_url": url,
            "source_product_id": product_id,
            "currency": "CNY",
        }


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else ""
    if not u:
        print("用法: python3 -m src.collector.1688_fetcher \"https://detail.1688.com/offer/xxx.html\" [cdp_port]")
        sys.exit(2)
    port = int(sys.argv[2]) if len(sys.argv) > 2 else None
    try:
        r = fetch_1688(u, cdp_port=port)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    except RequiresLoginError as e:
        print("[NEED_LOGIN]", e)
        sys.exit(3)
    except FetcherError as e:
        print("[FETCH_ERROR]", e)
        sys.exit(4)
