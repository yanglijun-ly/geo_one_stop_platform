import asyncio
import json
from sqlalchemy import select, desc
from app.core.database import SessionLocal
from app.models.publish import PublishTask
from app.models.enums import PublishPlatform

async def main():
    async with SessionLocal() as s:
        q = await s.execute(
            select(PublishTask).where(PublishTask.platform == PublishPlatform.NETEASE).order_by(desc(PublishTask.id)).limit(5)
        )
        tasks = q.scalars().all()
        if not tasks:
            # try string compare
            q = await s.execute(select(PublishTask).order_by(desc(PublishTask.id)).limit(10)
            )
            tasks = q.scalars().all()
        for t in tasks:
            print("=" * 60)
            print("id", t.id, "status", t.status, "platform", t.platform)
            print("article", t.article_id, "account", t.account_id)
            print("error", (t.error_message or t.message or "")[:500] if hasattr(t, 'error_message') else getattr(t, 'message', None))
            for attr in ("error_message", "message", "result_url", "url", "logs", "result_detail", "detail", "fail_reason"):
                if hasattr(t, attr):
                    val = getattr(t, attr)
                    if val:
                        text = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
                        print(attr, text[:800])

asyncio.run(main())
