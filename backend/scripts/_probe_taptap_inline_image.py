"""Probe TapTap topic editor inline image insert (Slate .tap-editor)."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.taptap import TapTapPublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_taptap_37"
IMG = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\dd648d7c1c6645b3bf0147a257b29810.png"
URL = "https://www.taptap.cn/creator/edit?type=topic"
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_inline_image_probe.json"
)
SHOT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_inline_image_probe.png"
)

DOM_PROBE_JS = """() => {
  const q = (sel) => [...document.querySelectorAll(sel)];
  const files = q('input[type=file]').map((el, idx) => ({
    idx,
    accept: el.getAttribute('accept') || '',
    cls: String(el.className || '').slice(0, 120),
    hidden: !!(el.offsetParent === null && el.getAttribute('type') === 'file'),
    display: getComputedStyle(el).display,
    parentCls: el.parentElement ? String(el.parentElement.className || '').slice(0, 100) : '',
  }));
  const toolbarRoots = [
    ...q('.create-editor'),
    ...q('[class*=editor-toolbar]'),
    ...q('[class*=EditorToolbar]'),
    ...q('.create-editor__toolbar'),
    ...q('.editor-toolbar'),
    ...q('.tap-editor-toolbar'),
  ];
  const toolbarItems = [];
  const roots = toolbarRoots.length ? toolbarRoots : [document.body];
  for (const root of roots) {
    for (const el of root.querySelectorAll('button, [role=button], a, div, span, i, svg, label')) {
      const title = el.getAttribute('title') || '';
      const aria = el.getAttribute('aria-label') || '';
      const cls = String(el.className || '');
      const text = (el.innerText || '').trim().slice(0, 24);
      const hit = /图片|image|Image|上传|photo|picture|插图|icon-image|image-/i.test(title + aria + cls + text);
      if (!hit && text.length > 20) continue;
      if (!hit && !/(提及|话题|投票|@)/.test(text) && cls.length > 80) continue;
      if (hit || /提及|话题|投票|上传图片/.test(text)) {
        toolbarItems.push({
          tag: el.tagName,
          text,
          title,
          aria,
          cls: cls.slice(0, 100),
        });
        if (toolbarItems.length >= 60) break;
      }
    }
    if (toolbarItems.length >= 60) break;
  }
  const editor = document.querySelector('.tap-editor[contenteditable=true], .tap-editor');
  const editorImgs = editor ? [...editor.querySelectorAll('img')].map((i) => ({
    src: i.src,
    cls: String(i.className || '').slice(0, 80),
    w: i.naturalWidth,
    h: i.naturalHeight,
  })) : [];
  const createEditorText = (document.querySelector('.create-editor') || {}).innerText || '';
  return {
    url: location.href,
    createEditorText: createEditorText.slice(0, 600),
    fileInputs: files,
    toolbarItems,
    editorImgs,
    editorHtml: editor ? (editor.innerHTML || '').slice(0, 800) : '',
  };
}"""


async def capture_network(page, bucket: list) -> None:
    async def on_request(req):
        if req.method not in {"POST", "PUT"}:
            return
        u = req.url
        if not any(
            k in u.lower()
            for k in (
                "upload",
                "qiniu",
                "image",
                "file",
                "moment",
                "create-topic",
                "send-file",
            )
        ):
            return
        entry = {"kind": "request", "method": req.method, "url": u[:320]}
        try:
            pt = req.post_data
            if pt:
                entry["post_data"] = pt[:400]
        except Exception:
            pass
        bucket.append(entry)

    async def on_response(resp):
        u = resp.url
        if resp.request.method not in {"POST", "PUT"}:
            return
        if not any(
            k in u.lower()
            for k in (
                "upload",
                "qiniu",
                "image-upload",
                "send-file",
                "create-topic",
                "moment-draft",
            )
        ):
            return
        try:
            body = await resp.text()
        except Exception as exc:
            body = str(exc)
        bucket.append(
            {
                "kind": "response",
                "status": resp.status,
                "url": u[:320],
                "body": (body or "")[:1200],
            }
        )

    page.on("request", on_request)
    page.on("response", on_response)


async def try_insert(page, img_path: str, log: list) -> bool:
    """Try toolbar / file-input paths for inline image in .tap-editor."""
    pub = TapTapPublisher()
    await pub._dismiss_editor_dialogs(page, prefer_fresh=True)

    editor = page.locator(
        ".tap-editor[contenteditable='true'], .tap-editor, [contenteditable='true']"
    ).first
    await editor.click(timeout=8_000)
    await page.wait_for_timeout(400)

    # 1) visible/hidden file inputs scoped to editor area
    scoped_selectors = (
        ".create-editor input[type=file]",
        ".tap-editor input[type=file]",
        "input[type=file][accept*='image']",
        "input[type=file]",
    )
    for sel in scoped_selectors:
        loc = page.locator(sel)
        n = await loc.count()
        if not n:
            continue
        log.append(f"file_inputs {sel} count={n}")
        for i in range(min(n, 3)):
            try:
                await loc.nth(i).set_input_files(img_path, timeout=10_000)
                log.append(f"set_input_files ok {sel}[{i}]")
                await page.wait_for_timeout(4000)
                imgs = await page.evaluate(
                    """() => {
                      const ed = document.querySelector('.tap-editor');
                      return ed ? ed.querySelectorAll('img').length : 0;
                    }"""
                )
                if imgs:
                    return True
            except Exception as exc:
                log.append(f"set_input_files fail {sel}[{i}]: {exc}")

    # 2) toolbar buttons (image-related)
    btn_selectors = (
        "[title*='图片']",
        "[aria-label*='图片']",
        "[class*='image']",
        "[class*='Image']",
        "button:has-text('图片')",
        ".create-editor button",
        ".create-editor [class*='toolbar'] *",
    )
    for sel in btn_selectors:
        loc = page.locator(sel)
        try:
            cnt = await loc.count()
        except Exception:
            continue
        for i in range(min(cnt, 8)):
            item = loc.nth(i)
            try:
                if not await item.is_visible(timeout=400):
                    continue
            except Exception:
                continue
            label = ""
            try:
                label = (await item.evaluate(
                    "(el) => (el.getAttribute('title')||el.getAttribute('aria-label')||el.className||el.innerText||'').slice(0,60)"
                )) or ""
            except Exception:
                pass
            log.append(f"try_click {sel}[{i}] label={label!r}")
            try:
                async with page.expect_file_chooser(timeout=2_500) as fc_info:
                    await item.click(timeout=3_000)
                chooser = await fc_info.value
                await chooser.set_files(img_path)
                log.append("file_chooser ok")
                await page.wait_for_timeout(4000)
                if await page.evaluate(
                    "() => document.querySelector('.tap-editor img') !== null"
                ):
                    return True
            except Exception:
                try:
                    await item.click(timeout=3_000)
                except Exception as exc:
                    log.append(f"click fail: {exc}")
                    continue
                await page.wait_for_timeout(1500)
                for text in ("本地上传", "上传图片", "上传", "添加图片", "从本地上传"):
                    try:
                        btn = page.get_by_text(text, exact=False).first
                        if not await btn.is_visible(timeout=500):
                            continue
                        async with page.expect_file_chooser(timeout=3_000) as fc_info:
                            await btn.click(timeout=3_000)
                        await (await fc_info.value).set_files(img_path)
                        log.append(f"modal_upload {text}")
                        await page.wait_for_timeout(4000)
                        if await page.evaluate(
                            "() => document.querySelector('.tap-editor img') !== null"
                        ):
                            return True
                    except Exception as exc:
                        log.append(f"modal {text}: {exc}")
                fi = page.locator(
                    ".tap-dialog input[type=file], .tap-modal input[type=file], .van-popup input[type=file], input[type=file]"
                )
                if await fi.count():
                    try:
                        await fi.first.set_input_files(img_path)
                        log.append("dialog file input ok")
                        await page.wait_for_timeout(4000)
                        if await page.evaluate(
                            "() => document.querySelector('.tap-editor img') !== null"
                        ):
                            return True
                    except Exception as exc:
                        log.append(f"dialog file: {exc}")

    # 3) slash / menu near @提及 — click each short toolbar chip
    for text in ("上传图片", "图片", "插图"):
        try:
            chip = page.get_by_text(text, exact=True).first
            if not await chip.is_visible(timeout=600):
                continue
            log.append(f"chip {text}")
            async with page.expect_file_chooser(timeout=3_000) as fc_info:
                await chip.click(timeout=3_000)
            await (await fc_info.value).set_files(img_path)
            await page.wait_for_timeout(4000)
            if await page.evaluate(
                "() => document.querySelector('.tap-editor img') !== null"
            ):
                return True
        except Exception as exc:
            log.append(f"chip {text}: {exc}")

    # 4) paste HTML with remote img (control — does Slate accept img tag?)
    try:
        await editor.click()
        await page.evaluate(
            """() => {
              const el = document.querySelector('.tap-editor');
              if (!el) return;
              el.focus();
              document.execCommand('insertHTML', false, '<p><img src="https://img2-tc.tapimg.com/moment/etag/test.png/_tap_ugc.jpg" /></p>');
            }"""
        )
        log.append("insertHTML remote img probe")
        await page.wait_for_timeout(1000)
    except Exception as exc:
        log.append(f"insertHTML: {exc}")

    return bool(
        await page.evaluate(
            "() => (document.querySelector('.tap-editor img')||{}).src || ''"
        )
    )


async def main() -> None:
    net: list[dict] = []
    result: dict = {"url": URL, "image": IMG}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_taptap_37")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await capture_network(page, net)

        pub = TapTapPublisher()
        await page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3500)
        await pub._dismiss_editor_dialogs(page, prefer_fresh=True)
        await page.wait_for_timeout(800)

        result["dom_before"] = await page.evaluate(DOM_PROBE_JS)
        insert_log: list[str] = []
        inserted = await try_insert(page, IMG, insert_log)
        result["insert_log"] = insert_log
        result["inserted"] = inserted

        await page.wait_for_timeout(2000)
        for lab in ("确定", "确认", "完成", "使用", "插入"):
            try:
                b = page.locator(".tap-dialog button, .tap-modal button").filter(
                    has_text=re.compile(rf"^{lab}$")
                ).first
                if await b.is_visible(timeout=500):
                    await b.click(timeout=2_000)
                    await page.wait_for_timeout(800)
                    insert_log.append(f"confirmed {lab}")
            except Exception:
                pass

        result["dom_after"] = await page.evaluate(DOM_PROBE_JS)
        editor_state = await page.evaluate(
            """() => {
              const ed = document.querySelector('.tap-editor');
              if (!ed) return {found: false};
              const imgs = [...ed.querySelectorAll('img')];
              return {
                found: true,
                textLen: (ed.innerText||'').trim().length,
                imgCount: imgs.length,
                imgSrcs: imgs.map(i => i.src),
                htmlSnippet: (ed.innerHTML||'').slice(0, 1200),
              };
            }"""
        )
        result["editor_state"] = editor_state
        result["network"] = net[-40:]
        result["recommended"] = {}

        # derive patterns
        upload_urls = [x["url"] for x in net if x.get("kind") == "response" and "upload" in x.get("url", "").lower()]
        token_urls = [x["url"] for x in net if "image-upload-token" in x.get("url", "")]
        result["upload_api_patterns"] = {
            "image_upload_token": token_urls[:3],
            "qiniu_upload": [u for u in upload_urls if "qiniup" in u][:3],
            "other_upload_responses": upload_urls[:8],
        }
        srcs = editor_state.get("imgSrcs") or []
        result["img_src_patterns"] = srcs
        if srcs:
            result["recommended"]["approach"] = "see insert_log for working selector"
        else:
            result["recommended"]["approach"] = (
                "No img in .tap-editor after probes; check dom_before toolbarItems and fileInputs"
            )

        OUT.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(SHOT), full_page=True)
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", OUT)
        print("inserted", inserted, "imgs", editor_state.get("imgCount"))
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
