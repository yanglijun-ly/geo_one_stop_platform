"""Probe NetEase picupload / batchUploadImgUrl / publishV2 response bodies."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.dom_utils import fill_first_visible
from app.services.publish.netease import NeteasePublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_netease_41"
EDITOR = "https://mp.163.com/subscribe_v4/index.html#/article-publish?wemediaId=W7690663108383322522"
OUT = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_api_probe.json")
IMG = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\0a1df6015dd045f4b4cd64c6c8fd5995.png")
WID = "W7690663108383322522"


async def main() -> None:
    pub = NeteasePublisher()
    captured: list[dict] = []

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_netease_41")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_response(resp):
            u = resp.url
            if any(
                k in u
                for k in (
                    "publishV2",
                    "picupload",
                    "batchUpload",
                    "upload/token",
                    "addPic",
                    "nos/upload",
                    "coverPic",
                )
            ):
                try:
                    text = await resp.text()
                except Exception as e:
                    text = f"<err {e}>"
                captured.append(
                    {
                        "status": resp.status,
                        "url": u[:260],
                        "method": resp.request.method,
                        "body": text[:1500],
                    }
                )

        page.on("response", on_response)

        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(4000)

        # --- try API uploads via context.request ---
        data = IMG.read_bytes() if IMG.is_file() else b""
        api_results: dict[str, Any] = {}

        # 1) /api/v3/upload/picupload
        try:
            r = await ctx.request.post(
                f"https://mp.163.com/api/v3/upload/picupload?wemediaId={WID}",
                multipart={
                    "file": {
                        "name": IMG.name,
                        "mimeType": "image/png",
                        "buffer": data,
                    }
                },
                headers={"referer": EDITOR, "origin": "https://mp.163.com"},
                timeout=60_000,
            )
            api_results["picupload"] = {"status": r.status, "body": (await r.text())[:800]}
        except Exception as e:
            api_results["picupload"] = {"error": str(e)}

        # 2) variants of picupload field names
        for field in ("pic", "image", "upload", "imgFile"):
            try:
                r = await ctx.request.post(
                    f"https://mp.163.com/api/v3/upload/picupload?wemediaId={WID}",
                    multipart={
                        field: {
                            "name": IMG.name,
                            "mimeType": "image/png",
                            "buffer": data,
                        }
                    },
                    headers={"referer": EDITOR, "origin": "https://mp.163.com"},
                    timeout=60_000,
                )
                api_results[f"picupload_{field}"] = {
                    "status": r.status,
                    "body": (await r.text())[:500],
                }
            except Exception as e:
                api_results[f"picupload_{field}"] = {"error": str(e)}

        # 3) batchUploadImgUrl with local absolute path won't work; try with data URL skip
        # First get a remote URL via cover upload DOM, then batch
        try:
            r = await ctx.request.post(
                f"https://mp.163.com/api/v2/upload/batchUploadImgUrl?wemediaId={WID}",
                data=json.dumps(
                    {
                        "urls": [
                            "https://static.ws.126.net/163/mp/college/static/media/icon_image.7dd56d63.svg"
                        ]
                    }
                ),
                headers={
                    "referer": EDITOR,
                    "origin": "https://mp.163.com",
                    "content-type": "application/json",
                },
                timeout=60_000,
            )
            api_results["batchUploadImgUrl"] = {
                "status": r.status,
                "body": (await r.text())[:800],
            }
        except Exception as e:
            api_results["batchUploadImgUrl"] = {"error": str(e)}

        # 4) ugc upload token
        try:
            r = await ctx.request.get(
                f"https://mp.163.com/ugc/upload/token?wemediaId={WID}",
                headers={"referer": EDITOR},
                timeout=30_000,
            )
            api_results["ugc_token"] = {"status": r.status, "body": (await r.text())[:800]}
        except Exception as e:
            api_results["ugc_token"] = {"error": str(e)}

        # Fill editor and publish with longer body + try cover auto
        await fill_first_visible(page, pub.title_selectors, "API探测标题足够长一二三四")
        long_body = "<p>" + ("网易图文探测正文。" * 30) + "</p>"
        await pub._paste_netease_html(page, long_body)
        await page.wait_for_timeout(800)

        # cover auto
        try:
            await page.locator("label.cover-pic__radio").filter(
                has_text=re.compile(r"^自动$")
            ).first.click(timeout=3000)
        except Exception:
            pass

        # capture publish response
        await pub._click_exact_footer_button(page, prefer_draft=False)
        await page.wait_for_timeout(5000)

        # scrape JS chunks mentioning picupload for request shape
        scripts = await page.evaluate(
            """() => [...document.querySelectorAll('script[src]')].map(s => s.src)"""
        )
        snippets: list[str] = []
        for src in scripts:
            if "static.ws.126.net" not in src and "mp.163.com" not in src:
                continue
            try:
                body = await (await page.request.get(src)).text()
            except Exception:
                continue
            for key in ("picupload", "batchUploadImgUrl", "upfile.m.163.com", "nos/upload"):
                idx = body.find(key)
                if idx >= 0:
                    snippets.append(f"{src[-60:]}::{key}::{body[max(0, idx-120):idx+280]}")

        OUT.write_text(
            json.dumps(
                {
                    "api_results": api_results,
                    "captured": captured[:40],
                    "snippets": snippets[:30],
                    "url": page.url,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("wrote", OUT)
        await ctx.close()


# typing for dict
from typing import Any  # noqa: E402

if __name__ == "__main__":
    asyncio.run(main())
