"""AI 标题优化模块（本地规则引擎，离线、零额外依赖）。

把 1688 中文标题 → Ozon 上架标题：

- title_en：英文标题（去营销词/违规词，按 Ozon 标题规范拼装）
- title_ru：俄文标题（预留。复用 src.translator 的词表，词表未命中则保留英文，标记 NEEDS_REVIEW）
- seo_keywords：SEO 关键词（从标题抽取的英文属性词/品类词）

规则：
1. 剔除供应商营销词（厂家直销/现货/包邮/爆款/一件代发…）与内部货号（长数字）。
2. 剔除 Ozon 违规/受限词（违禁品、夸大医疗/功效、绝对化用语等）。
3. 通过 config/title_map.json 的中→英词表把中文品类/属性映射为英文。
4. 拼装顺序：品类词 + 核心属性 + 材质/颜色 —— 符合 Ozon 标题可读规范。
5. 标题上限对齐 Ozon 建议（英文 ≤ 180 字符，超出截断并提示）。

原则：不虚构品牌、不夸大，缺失词标 NEEDS_REVIEW。绝不把 1688 供应商原始标题原样直传。
"""
from __future__ import annotations

import json
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# 与 src.translator.localizer 一致的 1688 供应商营销词 / 内部货号噪声
_NOISE_PATTERNS = [
    r"厂家直销", r"厂家", r"直销", r"现货", r"批发", r"包邮", r"一件代发",
    r"热销", r"爆款", r"抖音同款", r"网红", r"同款", r"ins同款",
    r"特价", r"促销", r"清仓", r"限时", r"秒杀", r"赠品", r"送礼",
    r"新款", r"当下", r"必备", r"精选", r"正品", r"原单", r"尾货",
    r"\b[0-9]{6,}\b",        # 长数字内部货号
]

# Ozon 受限/违规词（命中则整词剔除并记录）。保持精简，可按需追加。
_BANNED_WORDS = [
    "违禁", "禁售", "仿冒", "假货", "高仿", "A货", "毒品", "武器",
    "枪支", "管制", "处方药", "医疗", "治疗", "治愈", "抗癌",
    "减肥", "丰胸", "生发", "壮阳", "保健品", "食品药品",
    "顶级", "第一", "最好", "最低价", "纯天然无任何副作用",
]

_OZON_MAX_LEN = 180


def _load_word_map() -> dict:
    path = os.path.join(BASE, "config", "title_map.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    return {}


class TitleOptimizer:
    """把 1688 中文标题优化为 Ozon 上架标题。"""

    def __init__(self, title_map_path: str = ""):
        self.map = _load_word_map()
        if title_map_path and os.path.exists(title_map_path):
            with open(title_map_path, encoding="utf-8") as f:
                self.map = json.load(f) or self.map

    # ---- 清理 ----
    def clean(self, raw: str) -> str:
        """去营销词、去违规词、压缩空白。"""
        t = raw or ""
        banned_hit = []
        for p in _NOISE_PATTERNS:
            t = re.sub(p, "", t)
        for w in _BANNED_WORDS:
            if w in t:
                banned_hit.append(w)
                t = t.replace(w, "")
        t = re.sub(r"\s+", " ", t).strip(" -—|,，。")
        return t, banned_hit

    # ---- 中→英映射 ----
    def _translate(self, seg: str) -> str:
        seg = seg.strip()
        if not seg:
            return ""
        if seg in self.map:
            return self.map[seg]
        return ""  # 未命中→不在标题里保留中文营销词，留给属性/描述

    def extract_en_words(self, text: str) -> list:
        """从清理后的标题中提取得分最高的英文品类/属性词，用于 SEO 与标题拼装。"""
        words = []
        # 优先整段命中
        if text in self.map:
            en = self.map[text]
            if en not in words:
                words.append(en)
            return words
        # 逐词尝试（最长优先，避免“毛巾”拆成“毛”“巾”）
        remaining = text
        matched = []
        keys = sorted(self.map.keys(), key=len, reverse=True)
        i = 0
        while i < len(remaining):
            hit = None
            for k in keys:
                if k and remaining.startswith(k, i):
                    hit = self.map[k]
                    matched.append(hit)
                    i += len(k)
                    break
            if hit is None:
                i += 1  # 汉字/未匹配字符跳过
        # 去重保序
        for m in matched:
            if m not in words:
                words.append(m)
        return words

    # ---- 标题拼装 ----
    def build_en_title(self, en_words: list) -> str:
        """Ozon 英文标题 = 品类词 + 属性词（去重合并，空格连接）。"""
        seen = []
        for w in en_words:
            for part in str(w).split():
                part = part.strip()
                if part and part not in seen:
                    seen.append(part)
        title = " ".join(seen[:16]).strip()  # 控制词数，避免冗长
        if len(title) > _OZON_MAX_LEN:
            title = title[:_OZON_MAX_LEN].rstrip()
        return title

    # ---- SEO 关键词 ----
    def build_seo(self, en_words: list) -> list:
        """SEO 关键词 = 去重后的英文词（供标题推广/搜索优化），不虚构。"""
        out = []
        for w in en_words:
            parts = str(w).replace("/", " ").split()
            for p in parts:
                p = p.strip()
                if p and p not in out:
                    out.append(p)
        return out[:10]

    # ---- 俄文预留 ----
    def build_ru_title(self, zh_title: str) -> tuple:
        """俄文标题（预留）。复用 src.translator 词表；缺失词保留英文并标记。

        返回 (title_ru, needs_review, missing_words)。
        """
        try:
            sys.path.insert(0, BASE)
            from src.translator.localizer import ProductLocalizer
            zh_path = os.path.join(BASE, "config", "term_map.json")
            loc = ProductLocalizer(zh_path)
            ru_clean, _ = self.clean(zh_title)
            title_ru = loc.to_russian(ru_clean)
            missing = [w for w in re.findall(r"[\u4e00-\u9fff]+", ru_clean)
                       if w not in loc.term_map]
            needs_review = bool(missing)
            if len(title_ru) > _OZON_MAX_LEN:
                title_ru = title_ru[:_OZON_MAX_LEN].rstrip()
            return title_ru, needs_review, missing
        except Exception:
            return "", True, ["俄语词表不可用"]

    # ---- 主入口 ----
    def optimize(self, zh_title: str) -> dict:
        """输入中文 1688 标题，输出结构化 Ozon 标题。"""
        cleaned, banned = self.clean(zh_title)
        en_words = self.extract_en_words(cleaned)
        title_en = self.build_en_title(en_words)
        seo = self.build_seo(en_words)
        title_ru, ru_review, ru_missing = self.build_ru_title(zh_title)

        return {
            "title_original": (zh_title or "").strip(),
            "title_cleaned_zh": cleaned,
            "title_en": title_en,
            "title_ru": title_ru,
            "seo_keywords": seo,
            "banned_words_removed": banned,
            "ru_needs_review": ru_review,
            "ru_missing_words": ru_missing,
        }


# 直接运行示例
if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="标题优化")
    ap.add_argument("title", nargs="?", default="厂家直销纯棉短袖T恤 黑色 宽松 休闲 夏季 2026爆款"
                                               "网红同款 现货 ￥12345678")
    args = ap.parse_args()
    r = TitleOptimizer().optimize(args.title)
    print(json.dumps(r, ensure_ascii=False, indent=2))
