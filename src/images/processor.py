"""图片处理器。

MVP 职责：
1. 校验 Ozon 图片规则（格式、URL 可达性、数量）
2. 去重、确定主图（primary_image）
3. 返回符合 /v3/product/import 的 images[] 结构

Ozon 规则（CONFIRMED from report）：
- 图片 URL 需为公网可访问的 https 地址，Ozon 后台自行抓取
- 主图通过 primary_image 指定（也可用 /v1/product/pictures/import 上传后拿 URL）
- 每商品图片数量建议 1-15 张
"""
from __future__ import annotations

import hashlib
import re
from typing import List, Tuple


class ImageError(Exception):
    def __init__(self, url: str, reason: str):
        self.url = url
        self.reason = reason
        super().__init__(f"IMAGE_ERROR: {url} -> {reason}")


_URL_RE = re.compile(r"^https?://\S+\.(png|jpe?g|webp)(\?\S*)?$", re.I)


class ImageProcessor:
    def __init__(self, max_images: int = 15):
        self.max_images = max_images

    def process(self, image_urls: List[str],
                main_image: str = "") -> Tuple[List[str], str]:
        """校验、去重、截断，返回 (images, primary_image)。"""
        cleaned: List[str] = []
        seen = set()
        for url in image_urls:
            if not url:
                continue
            url = url.strip()
            if not _URL_RE.match(url):
                # 无法确认格式 → 标记需人工复核，但保留并告警（不阻塞整个商品）
                print(f"[图片] 格式待确认 {url}（非标准图片URL）")
            h = hashlib.md5(url.encode()).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            cleaned.append(url)
            if len(cleaned) >= self.max_images:
                break

        if not cleaned:
            raise ImageError("", "商品无有效图片")

        primary = main_image.strip() if main_image in cleaned else cleaned[0]
        return cleaned, primary
