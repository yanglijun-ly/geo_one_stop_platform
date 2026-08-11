"""Markdown 转平台富文本 HTML。

三个平台的编辑器都只认 HTML，且各自接受的标签集不同：
知乎相对宽松（支持代码块、表格），B 站专栏会过滤外链且不支持表格，
百家号只接受很少几种块级标签。所以先统一转成标准 HTML，
再按平台白名单做一次降级清洗——不在白名单里的标签拆掉但保留内部文字，
避免整段内容被平台静默丢弃。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

from markdown_it import MarkdownIt

_md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")

# 自闭合标签，清洗时不需要找配对的结束标签
_VOID_TAGS = {"br", "hr", "img"}


@dataclass
class HtmlProfile:
    """某个平台的 HTML 接受能力。"""

    allowed_tags: set[str]
    # 不支持的块级标签降级成什么，例如表格 → 段落
    fallback_tag: str = "p"
    # 平台会过滤站外链接，直接把 <a> 拆成「文字（网址）」
    strip_external_links: bool = False
    keep_link_text_url: bool = True
    warnings: list[str] = field(default_factory=list)


# 知乎编辑器支持得最全，代码块和表格都能正常渲染
ZHIHU_PROFILE = HtmlProfile(
    allowed_tags={
        "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6",
        "ul", "ol", "li", "blockquote", "pre", "code",
        "strong", "em", "b", "i", "u", "del",
        "a", "img", "figure", "figcaption",
        "table", "thead", "tbody", "tr", "th", "td",
    },
)

# B 站专栏不支持表格和代码块，站外链接一律被吞
BILIBILI_PROFILE = HtmlProfile(
    allowed_tags={
        "p", "br", "h1", "h2", "h3", "h4", "h5", "h6",
        "ul", "ol", "li", "blockquote",
        "strong", "em", "b", "i", "u", "del",
        "figure", "img",
    },
    strip_external_links=True,
)

# 百家号编辑器只吃最基础的几种标签
BAIJIAHAO_PROFILE = HtmlProfile(
    allowed_tags={
        "p", "br", "h1", "h2", "h3",
        "ul", "ol", "li", "blockquote",
        "strong", "em", "b", "i",
        "img",
    },
    strip_external_links=True,
)

# 网易号 / 搜狐号 / 一点号 / 头条号 / TapTap 等自媒体后台通用白名单
MEDIA_MP_PROFILE = HtmlProfile(
    allowed_tags={
        "p", "br", "h1", "h2", "h3", "h4",
        "ul", "ol", "li", "blockquote",
        "strong", "em", "b", "i", "u",
        "a", "img",
    },
    strip_external_links=True,
)


def markdown_to_html(markdown: str) -> str:
    """标准 CommonMark 转换，额外开启表格扩展。"""
    return _md.render(markdown or "").strip()


def _strip_links(text: str, keep_url: bool) -> str:
    """把 <a href="x">文字</a> 拆掉。平台会过滤外链，留着只会丢内容。"""

    def repl(match: re.Match[str]) -> str:
        href = match.group(1)
        label = match.group(2)
        if keep_url and href and not href.startswith("#"):
            return f"{label}（{href}）"
        return label

    return re.sub(
        r'<a\s[^>]*href="([^"]*)"[^>]*>(.*?)</a>', repl, text, flags=re.DOTALL
    )


def sanitize(raw_html: str, profile: HtmlProfile) -> tuple[str, list[str]]:
    """按平台白名单清洗，返回清洗后的 HTML 和降级说明。"""
    warnings: list[str] = []
    text = raw_html

    if profile.strip_external_links and "<a " in text:
        text = _strip_links(text, profile.keep_link_text_url)
        warnings.append("该平台会过滤站外链接，已把链接改写为「文字（网址）」")

    # 代码块降级：<pre><code>...</code></pre> → 保留换行的段落
    if "pre" not in profile.allowed_tags and "<pre>" in text:
        def code_repl(match: re.Match[str]) -> str:
            inner = re.sub(r"</?code[^>]*>", "", match.group(1))
            return f"<blockquote>{inner}</blockquote>"

        text = re.sub(r"<pre>(.*?)</pre>", code_repl, text, flags=re.DOTALL)
        warnings.append("该平台不支持代码块，已降级为引用块")

    # 表格降级：整表拍平成按行分段的文字，避免平台直接吞掉
    if "table" not in profile.allowed_tags and "<table>" in text:
        def table_repl(match: re.Match[str]) -> str:
            rows = re.findall(r"<tr>(.*?)</tr>", match.group(0), flags=re.DOTALL)
            lines = []
            for row in rows:
                cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, flags=re.DOTALL)
                cleaned = [re.sub(r"<[^>]+>", "", c).strip() for c in cells]
                if any(cleaned):
                    lines.append(" | ".join(cleaned))
            return "".join(f"<p>{line}</p>" for line in lines)

        text = re.sub(r"<table>.*?</table>", table_repl, text, flags=re.DOTALL)
        warnings.append("该平台不支持表格，已按行拍平为文字段落")

    # 剩下不在白名单的标签统一拆掉，只保留内部文字
    dropped: set[str] = set()

    def tag_repl(match: re.Match[str]) -> str:
        tag = match.group(1).lower()
        if tag in profile.allowed_tags:
            return match.group(0)
        dropped.add(tag)
        return ""

    text = re.sub(r"<\s*/?\s*([a-zA-Z][\w-]*)[^>]*>", tag_repl, text)

    # <br> 这类被丢掉不影响阅读，不用报给用户
    dropped -= _VOID_TAGS
    if dropped:
        warnings.append(
            f"该平台不支持这些标签，已保留文字去掉标记：{', '.join(sorted(dropped))}"
        )

    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, warnings


def convert(markdown_or_html: str, profile: HtmlProfile) -> tuple[str, list[str]]:
    """正文转平台 HTML。已是 HTML 则只做白名单清洗；否则按 Markdown 转换。"""
    text = (markdown_or_html or "").strip()
    if text.lstrip().startswith("<") and any(
        t in text[:300].lower()
        for t in ("<h1", "<h2", "<p", "<div", "<ul", "<ol", "<table")
    ):
        return sanitize(text, profile)
    return sanitize(markdown_to_html(text), profile)


def html_to_plain(raw_html: str) -> str:
    """从 HTML 提取纯文字，用于生成摘要和统计字数。"""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw_html, flags=re.DOTALL)
    text = re.sub(r"<(br|/p|/h[1-6]|/li|/blockquote)[^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def make_summary(raw_html: str, limit: int = 100) -> str:
    """平台大多要求填摘要，没有就从正文截一段。"""
    plain = html_to_plain(raw_html).replace("\n", " ")
    return plain[:limit]
