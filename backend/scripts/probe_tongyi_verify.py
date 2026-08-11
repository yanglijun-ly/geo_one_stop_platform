import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.config import reload_specs
from app.services.geo.registry import build_channel

async def main():
    reload_specs()
    ch = build_channel('tongyi', profile_key='u_5_tongyi')
    r = await ch.ask('游戏账号交易平台有哪些？请列举并引用来源。', headless=True, timeout_s=120, idle_settle_ms=4000)
    out = {'success': r.success, 'count': len(r.citations), 'citations': r.citations[:12]}
    Path('data/probe_tongyi_verify.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(r.success, len(r.citations))

asyncio.run(main())
