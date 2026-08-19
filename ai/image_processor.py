"""AI 图片处理模块（本地，纯 Pillow，无额外依赖）。

职责：
1. 下载图片（requests，参考系 UA）
2. 等比居中裁剪 / 调整尺寸到统一目标（默认 1500×1500，贴合 Ozon 主图规格）
3. 生成白底主图（RGBA 透明区域复合白底；非透明图保留原样，不做破坏性抠图）
4. 优化第一张图（主图）：下载 → 白底 → 居中 → 保存为 01_main.<ext>

重要边界：
- 本项目 Ozon 上传默认走**公网 URL 直传**（Ozon 后台自行抓图），本模块是**可选的本地增强**，
  upload.py 通过 --process-images 显式开启，不改变既有上传逻辑。
- 下载失败/无法解码的图会跳过并提示，绝不虚构图片。
"""
from __future__ import annotations

import io
import os
import re

import requests
from PIL import Image, ImageOps


class ImageProcessError(Exception):
    pass


_USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
               "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")

_DEFAULT_TARGET = (1500, 1500)


def _download(url: str, timeout: int = 15) -> bytes:
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": _USER_AGENT})
        r.raise_for_status()
        return r.content
    except Exception as e:  # noqa: BLE001
        raise ImageProcessError(f"下载失败 {url}: {e}")


def _load(data: bytes) -> Image.Image:
    try:
        return Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception as e:  # noqa: BLE001
        raise ImageProcessError(f"图片解码失败: {e}")


def center_crop(img, target=_DEFAULT_TARGET):
    """等比居中裁剪到目标尺寸（主图正方）."""
    tw, th = target
    w, h = img.size
    scale = max(tw / w, th / h)
    nw, nh = max(int(w * scale), tw), max(int(h * scale), th)
    img = img.resize((nw, nh), Image.LANCZOS)
    left = (nw - tw) // 2
    top = (nh - th) // 2
    return img.crop((left, top, left + tw, top + th))


def white_bg(img):
    """透明区域复合到白底；非透明图直接返回（不做破坏性抠图）。"""
    if img.mode != "RGBA":
        return img
    bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
    return Image.alpha_composite(bg, img)


def _save(img, out_path: str) -> str:
    ext = os.path.splitext(out_path)[1].lower() or ".jpg"
    final = img.convert("RGB")
    if ext in (".png",):
        final = img.convert("RGB").resize(img.size)  # PNG 也按 RGB 存主图用
    final.save(out_path, quality=92)
    return out_path


def process_image_url(url: str, out_path: str, target=_DEFAULT_TARGET,
                      white: bool = True) -> str:
    """单图：下载 → (可选白底) → 居中 → 保存。返回保存路径。"""
    data = _download(url)
    img = _load(data)
    if white:
        img = white_bg(img)
    img = center_crop(img, target)
    return _save(img, out_path)


def process_many(urls: list, out_dir: str, target=_DEFAULT_TARGET,
                 white: bool = True) -> list:
    """批量：下载并处理多图，返回成功处理的本地路径列表（失败跳过不阻塞）。"""
    os.makedirs(out_dir, exist_ok=True)
    result = []
    for i, url in enumerate(urls, start=1):
        if not url:
            continue
        try:
            ext_raw = os.path.splitext(url.split("?")[0])[1]
            ext = ".jpg" if ext_raw.lower() not in (".png", ".jpg", ".jpeg") else (".png" if ext_raw.lower()==".png" else ".jpg")
            name = f"{i:02d}{ext}"
            out_path = os.path.join(out_dir, name)
            process_image_url(url, out_path, target=target, white=white)
            result.append(out_path)
        except ImageProcessError as e:
            print(f"[图片] 跳过 {url}: {e}")
    return result


class ImageProcessor:
    """图片处理门面：供 upload.py 调用。"""

    def __init__(self, out_dir: str = "", target=(1500, 1500), white: bool = True):
        self.out_dir = out_dir or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "images")
        self.target = target
        self.white = white

    def process(self, urls: list) -> list:
        """下载并处理多图，返回处理后的本地路径列表。"""
        return process_many(urls, self.out_dir, target=self.target, white=self.white)

    def optimize_main(self, main_url: str) -> str:
        """优化第一张图（主图）：返回处理后的本地路径。"""
        os.makedirs(self.out_dir, exist_ok=True)
        out_path = os.path.join(self.out_dir, "01_main.jpg")
        return process_image_url(main_url, out_path, target=self.target, white=True)


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser(description="图片处理（本地）")
    ap.add_argument("--urls", nargs="+", required=True, help="图片URL列表")
    ap.add_argument("--out", default="data/images", help="输出目录")
    args = ap.parse_args()
    r = ImageProcessor(out_dir=args.out).process(args.urls)
    print(json.dumps({"processed": r}, ensure_ascii=False, indent=2))
