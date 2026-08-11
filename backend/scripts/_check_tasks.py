import json
import sqlite3

c = sqlite3.connect("data/geo.db")
rows = c.execute(
    """
    SELECT id, platform, status, error_message, result_url, started_at, finished_at, logs
    FROM publish_tasks
    ORDER BY id DESC
    LIMIT 8
    """
).fetchall()
for r in rows:
    print("=" * 60)
    print(f"task#{r[0]} platform={r[1]} status={r[2]}")
    print(f"started={r[5]} finished={r[6]}")
    print(f"err={(r[3] or '')[:300]}")
    print(f"url={r[4]}")
    if r[7]:
        try:
            logs = json.loads(r[7])
            for item in logs[-10:]:
                print(f"  [{item.get('level')}] {item.get('message', '')[:160]}")
        except Exception as exc:
            print("  logs parse error", exc)
