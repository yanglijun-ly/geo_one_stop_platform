"""Deeper probe: FormData fields, batchUpload form, in-page fetch, publish blockers."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.dom_utils import fill_first_visible
from app.services.publish.netease import NeteasePublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_netease_41"
EDITOR = "https://mp.163.com/subscribe_v4/index.html#/article-publish?wemediaId=W7690663108383322522"
OUT = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_api_probe2.json")
IMG = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\0a1df6015dd045f4b4cd64c6c8fd5995.png")
CHUNK = "https://static.ws.126.net/163/mp/college/static/js/main.52235f39.chunk.js"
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
                    "upload",
                    "addPic",
                    "coverPic",
                    "article",
                )
            ) and resp.request.method in {"POST", "PUT"}:
                try:
                    text = await resp.text()
                except Exception as e:
                    text = f"<err {e}>"
                captured.append(
                    {
                        "status": resp.status,
                        "url": u[:280],
                        "method": resp.request.method,
                        "body": text[:1200],
                    }
                )

        page.on("response", on_response)
        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3500)

        # Extract FormData append keys around picupload from chunk
        js = await (await page.request.get(CHUNK)).text()
        # find larger context around picupload FormData
        idx = js.find("/api/v3/upload/picupload")
        pic_snip = js[max(0, idx - 800) : idx + 500] if idx >= 0 else ""
        # find FROM / DOMAIN constants
        domain_hits = re.findall(r"DOMAIN:\"([^\"]+)\"", js)[:10]
        from_hits = re.findall(r"FROM:\"([^\"]+)\"", js)[:10]
        # FormData append names near picupload
        appends = re.findall(r'\.append\("([^"]+)"', pic_snip)

        # batchUpload context
        bidx = js.find("batchUploadImgUrl")
        batch_snip = js[max(0, bidx - 400) : bidx + 400] if bidx >= 0 else ""

        # publish validation messages
        val_msgs = sorted(
            set(
                re.findall(
                    r"[\u4e00-\u9fff]{2,20}(?:封面|声明|标题|正文|图片|发布)[\u4e00-\u9fff]{0,20}",
                    js,
                )
            )
        )[:80]

        results: dict[str, Any] = {
            "domain_hits": domain_hits,
            "from_hits": from_hits,
            "pic_appends": appends,
            "pic_snip": pic_snip,
            "batch_snip": batch_snip,
            "val_msgs": val_msgs,
        }

        data = IMG.read_bytes()

        # batchUpload with form-urlencoded + bucketName
        try:
            r = await ctx.request.post(
                f"https://mp.163.com/api/v2/upload/batchUploadImgUrl?wemediaId={WID}",
                form={
                    "bucketName": "dingyue",
                    "urls": "https://static.ws.126.net/163/mp/college/static/media/icon_image.7dd56d63.svg",
                },
                headers={
                    "referer": EDITOR,
                    "origin": "https://mp.163.com",
                },
                timeout=60_000,
            )
            results["batch_form"] = {"status": r.status, "body": (await r.text())[:1000]}
        except Exception as e:
            results["batch_form"] = {"error": str(e)}

        # in-page fetch FormData picupload (same origin cookies)
        upload_via_page = await page.evaluate(
            """async ({ b64, name, wid }) => {
              const bin = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
              const blob = new Blob([bin], { type: 'image/png' });
              const fd = new FormData();
              fd.append('file', blob, name);
              fd.append('from', 'mp');
              try {
                const resp = await fetch('/api/v3/upload/picupload?wemediaId=' + wid, {
                  method: 'POST',
                  body: fd,
                  credentials: 'include',
                });
                const text = await resp.text();
                return { status: resp.status, body: text.slice(0, 1000) };
              } catch (e) {
                return { error: String(e) };
              }
            }""",
            {
                "b64": __import__("base64").b64encode(data).decode(),
                "name": IMG.name,
                "wid": WID,
            },
        )
        results["page_picupload_file"] = upload_via_page

        # try more FormData field combos from snip
        for fields in (
            [("pic", "file"), ("from", "mp")],
            [("image", "file"), ("from", "neteasecode")],
            [("upfile", "file"), ("from", "mp")],
        ):
            key = "+".join(a for a, _ in fields)
            try:
                res = await page.evaluate(
                    """async ({ b64, name, wid, fields }) => {
                      const bin = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
                      const blob = new Blob([bin], { type: 'image/png' });
                      const fd = new FormData();
                      for (const [k, kind] of fields) {
                        if (kind === 'file') fd.append(k, blob, name);
                        else fd.append(k, kind);
                      }
                      const resp = await fetch('/api/v3/upload/picupload?wemediaId=' + wid, {
                        method: 'POST', body: fd, credentials: 'include',
                      });
                      return { status: resp.status, body: (await resp.text()).slice(0, 600) };
                    }""",
                    {
                        "b64": __import__("base64").b64encode(data).decode(),
                        "name": IMG.name,
                        "wid": WID,
                        "fields": [[a, b] for a, b in fields],
                    },
                )
                results[f"page_{key}"] = res
            except Exception as e:
                results[f"page_{key}"] = {"error": str(e)}

        # Cover DOM upload and capture network
        try:
            await page.locator("label.cover-pic__radio").filter(
                has_text=re.compile(r"^单图$")
            ).first.click(timeout=3000)
            await page.wait_for_timeout(500)
            fi = page.locator("input[type=file]").first
            await fi.set_input_files(str(IMG))
            await page.wait_for_timeout(5000)
        except Exception as e:
            results["cover_dom_err"] = str(e)

        # Fill long body with remote img then publish
        await fill_first_visible(page, pub.title_selectors, "图文API探测标题足够长")
        body = (
            "<p>"
            + ("正文需要足够字数才能顺利发布。" * 20)
            + '</p><p><img src="https://static.ws.126.net/163/mp/college/static/media/icon_image.7dd56d63.svg"></p>'
        )
        await pub._paste_netease_html(page, body)
        await page.wait_for_timeout(1000)

        await pub._click_exact_footer_button(page, prefer_draft=False)
        await page.wait_for_timeout(6000)

        hints = await page.evaluate(
            """() => {
              const texts = [];
              for (const el of document.querySelectorAll('body *')) {
                const t = (el.innerText || '').trim();
                if (!t || t.length > 80) continue;
                if (/封面|声明|上传|失败|成功|请|校验|必填|图片|字/.test(t)) texts.push(t);
              }
              return [...new Set(texts)].slice(0, 50);
            }"""
        )
        results["hints"] = hints
        results["captured"] = captured[:50]
        results["url"] = page.url

        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", OUT)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
