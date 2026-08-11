from app.db.session import SessionLocal
from app.models.article import Article
import re

s = SessionLocal()
a = s.get(Article, 5)
print("title", a.title if a else None)
c = (a.content or "") if a else ""
print("len", len(c))
imgs = re.findall(r'src=["\']([^"\']+)["\']', c, flags=re.I)
print("imgs", imgs[:15])
print("cover", getattr(a, "cover_url", None))
