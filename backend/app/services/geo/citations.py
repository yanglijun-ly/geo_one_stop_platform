"""从引用 URL 解析「来源平台」名称。

判定顺序：
1. 域名命中 DOMAIN_PLATFORM_MAP → 可读平台名
2. 未命中 → 交给 LLM 根据 URL/域名判断
3. 模型也判不出 → 「未知」，并保留原链接
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from app.services.llm.client import LLMClient

# 域名（可含子域）→ 来源平台。匹配时会逐级剥子域。
DOMAIN_PLATFORM_MAP: dict[str, str] = {
    # 账号交易相关（业务高频）
    "kejinshou.com": "氪金兽",
    "m.kejinshou.com": "氪金兽",
    "guangzhou315.com": "公众号",
    "www.guangzhou315.com": "公众号",
    "7881.com": "7881",
    "www.7881.com": "7881",
    "jiaoyimao.com": "交易猫",
    "www.jiaoyimao.com": "交易猫",
    "5173.com": "5173",
    "www.5173.com": "5173",
    # 常见媒体 / 社区
    "zhihu.com": "知乎",
    "zhuanlan.zhihu.com": "知乎",
    "baidu.com": "百度",
    "baijiahao.baidu.com": "百家号",
    "mbd.baidu.com": "百家号",
    "tieba.baidu.com": "贴吧",
    "sohu.com": "搜狐",
    "www.sohu.com": "搜狐",
    "sina.com.cn": "新浪",
    "finance.sina.com.cn": "新浪财经",
    "news.sina.com.cn": "新浪新闻",
    "qq.com": "腾讯",
    "new.qq.com": "腾讯新闻",
    "mp.weixin.qq.com": "公众号",
    "weixin.qq.com": "微信",
    "163.com": "网易",
    "www.163.com": "网易",
    "news.163.com": "网易新闻",
    "toutiao.com": "今日头条",
    "www.toutiao.com": "今日头条",
    "www.jiemian.com": "界面新闻",
    "jiemian.com": "界面新闻",
    "36kr.com": "36氪",
    "www.36kr.com": "36氪",
    "ifanr.com": "爱范儿",
    "sspai.com": "少数派",
    "juejin.cn": "掘金",
    "csdn.net": "CSDN",
    "blog.csdn.net": "CSDN",
    "jianshu.com": "简书",
    "www.jianshu.com": "简书",
    "douban.com": "豆瓣",
    "www.douban.com": "豆瓣",
    "bilibili.com": "哔哩哔哩",
    "www.bilibili.com": "哔哩哔哩",
    "xiaohongshu.com": "小红书",
    "www.xiaohongshu.com": "小红书",
    "weibo.com": "微博",
    "www.weibo.com": "微博",
    "thepaper.cn": "澎湃新闻",
    "www.thepaper.cn": "澎湃新闻",
    "cls.cn": "财联社",
    "www.cls.cn": "财联社",
    "yicai.com": "第一财经",
    "www.yicai.com": "第一财经",
    "wallstreetcn.com": "华尔街见闻",
    "www.wallstreetcn.com": "华尔街见闻",
    "huxiu.com": "虎嗅",
    "www.huxiu.com": "虎嗅",
    "go2yd.com": "一点资讯",
    "yidianzixun.com": "一点号",
    "mp.yidianzixun.com": "一点号",
    "geekpark.net": "极客公园",
    "www.geekpark.net": "极客公园",
    "ithome.com": "IT之家",
    "www.ithome.com": "IT之家",
    "cnblogs.com": "博客园",
    "www.cnblogs.com": "博客园",
    "segmentfault.com": "SegmentFault",
    "wikipedia.org": "维基百科",
    "zh.wikipedia.org": "维基百科",
    "github.com": "GitHub",
    "reuters.com": "路透社",
    "bloomberg.com": "彭博",
    "nytimes.com": "纽约时报",
    "bbc.com": "BBC",
    "bbc.co.uk": "BBC",
}

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)

# 进程内缓存：同一域名只问模型一次
_LLM_DOMAIN_CACHE: dict[str, str] = {}

_JUDGE_SYSTEM = """你是信息来源标注助手。根据网页 URL 判断其所属「来源平台」中文短名。
规则：
- 优先用大众熟知的站点/品牌名，如：知乎、氪金兽、交易猫、7881、公众号、今日头条、搜狐、网易新闻。
- 微信公众号文章（mp.weixin.qq.com）标「公众号」。
- 官网/不知名站点可用站点品牌名或主域名可读名；实在无法判断则填「未知」。
- 只输出 JSON，不要代码块，不要解释。
格式：{"items":[{"url":"原链接","source_platform":"平台名"}]}"""


def normalize_citation_url(url: str) -> str:
    """解包跳转链（如豆包 link.wtturl.cn?target=）为真实外链。"""
    value = (url or "").strip()
    if not value:
        return ""
    try:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        qs = parse_qs(parsed.query)
        target = (qs.get("target") or qs.get("url") or [""])[0]
        if target.startswith("http"):
            return unquote(target)
        if host in {"link.wtturl.cn", "link.wtturl.com"} and target:
            return unquote(target)
    except Exception:  # noqa: BLE001
        pass
    return value


def _hostname(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:  # noqa: BLE001
        return ""


def source_platform_from_url(url: str) -> str:
    """仅查域名映射表；认不出返回「未知」（不调模型）。"""
    if not url:
        return "未知"
    host = _hostname(url)
    if not host:
        return "未知"

    if host in DOMAIN_PLATFORM_MAP:
        return DOMAIN_PLATFORM_MAP[host]
    if host in _LLM_DOMAIN_CACHE:
        return _LLM_DOMAIN_CACHE[host]

    parts = host.split(".")
    for i in range(len(parts) - 1):
        candidate = ".".join(parts[i:])
        if candidate in DOMAIN_PLATFORM_MAP:
            return DOMAIN_PLATFORM_MAP[candidate]
        if candidate in _LLM_DOMAIN_CACHE:
            return _LLM_DOMAIN_CACHE[candidate]

    return "未知"


def enrich_citation(raw: dict) -> dict[str, Any]:
    """统一成 {url, title, source_platform}；保留引用匹配扩展字段。"""
    url = normalize_citation_url(str(raw.get("url") or "").strip())
    title = str(raw.get("title") or "").strip()
    platform = str(raw.get("source_platform") or "").strip() or source_platform_from_url(
        url
    )
    if platform in ("未知来源", ""):
        platform = "未知"
    out: dict[str, Any] = {
        "url": url,
        "title": title,
        "source_platform": platform,
    }
    for key in (
        "is_own",
        "matched_article_id",
        "matched_publish_task_id",
        "matched_account_id",
        "matched_platform",
        "matched_title",
        "matched_url",
        "channel",
    ):
        if key in raw:
            out[key] = raw[key]
    return out


def enrich_citations(items: list[dict] | None) -> list[dict[str, Any]]:
    """同步 enrichment：只做域名映射，未知保持「未知」。"""
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        citation = enrich_citation(item)
        key = citation["url"] or f"title:{citation['title']}"
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(citation)
    return result


def _parse_json_loose(text: str) -> dict:
    if not text:
        return {}
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        pass
    match = _JSON_BLOCK_RE.search(cleaned)
    if match:
        try:
            data = json.loads(match.group(0))
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


async def _llm_judge_platforms(
    client: LLMClient, urls: list[str]
) -> dict[str, str]:
    """批量让模型判断未知链接的来源平台。返回 url → platform。"""
    if not urls:
        return {}

    # 按域名去重提问，再回填到各 URL
    host_to_urls: dict[str, list[str]] = {}
    for url in urls:
        host = _hostname(url) or url
        host_to_urls.setdefault(host, []).append(url)

    pending_hosts = [h for h in host_to_urls if h not in _LLM_DOMAIN_CACHE]
    # 已有缓存的域名直接用
    mapping: dict[str, str] = {}
    for host, host_urls in host_to_urls.items():
        if host in _LLM_DOMAIN_CACHE:
            platform = _LLM_DOMAIN_CACHE[host]
            for u in host_urls:
                mapping[u] = platform

    if not pending_hosts:
        return mapping

    # 每批最多 20 个域名代表 URL
    batch_size = 20
    representatives = [
        host_to_urls[h][0] for h in pending_hosts if host_to_urls.get(h)
    ]
    for i in range(0, len(representatives), batch_size):
        batch = representatives[i : i + batch_size]
        lines = "\n".join(f"- {u}" for u in batch)
        user = (
            "请判断下列链接各自的来源平台：\n"
            f"{lines}\n\n"
            '输出 JSON：{"items":[{"url":"...","source_platform":"..."}]}'
        )
        try:
            result = await client.chat(_JUDGE_SYSTEM, user, temperature=0)
            data = _parse_json_loose(result.content)
            items = data.get("items")
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                platform = str(item.get("source_platform") or "").strip() or "未知"
                if platform in ("未知来源",):
                    platform = "未知"
                if not url:
                    continue
                host = _hostname(url)
                if host:
                    _LLM_DOMAIN_CACHE[host] = platform
                    for u in host_to_urls.get(host, [url]):
                        mapping[u] = platform
                else:
                    mapping[url] = platform
        except Exception as exc:  # noqa: BLE001 模型失败不影响主流程
            logger.warning(f"未知引用链接平台判断失败: {exc}")

    # 模型漏标的域名保持未知，写入缓存避免反复请求
    for host, host_urls in host_to_urls.items():
        if host in _LLM_DOMAIN_CACHE:
            continue
        # 若本批没有返回该 host，标未知并缓存
        _LLM_DOMAIN_CACHE[host] = "未知"
        for u in host_urls:
            mapping.setdefault(u, "未知")

    return mapping


async def enrich_citations_with_llm(
    client: LLMClient | None, items: list[dict] | None
) -> list[dict[str, str]]:
    """先走域名映射，未知链接再交给模型判断来源平台。"""
    base = enrich_citations(items)
    if client is None:
        return base

    unknowns = [c["url"] for c in base if c.get("source_platform") == "未知"]
    if not unknowns:
        return base

    judged = await _llm_judge_platforms(client, unknowns)
    for citation in base:
        if citation.get("source_platform") != "未知":
            continue
        platform = judged.get(citation["url"], "").strip()
        if platform:
            citation["source_platform"] = platform
    return base
