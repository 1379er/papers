#!/usr/bin/env python3
"""云端抓取脚本：由 GitHub Actions 定时运行。只用 Python 标准库。

每次运行：抓取 feeds.txt 里的所有源 -> 找出以前没见过的论文 -> 写成一个新的批次文件
site/data/batches/<时间>.json，并更新 site/data/index.json。手机网页读取这些文件。

  state/seen.txt            见过的论文标识（永久保留，用于去重）
  site/data/index.json      批次清单 + 各源抓取状态
  site/data/batches/*.json  每次抓到的新论文（只保留最近 RETENTION_DAYS 天）
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
FEEDS_PATH = BASE / "feeds.txt"
SEEN_PATH = BASE / "state" / "seen.txt"
DATA_DIR = BASE / "site" / "data"
BATCH_DIR = DATA_DIR / "batches"
INDEX_PATH = DATA_DIR / "index.json"
DROP_PATH = DATA_DIR / "drop.json"     # 撤回的论文 id（比如混进来的 accepted），手机页面会删掉未读的
FIXES_PATH = DATA_DIR / "fixes.json"   # 已发出论文的日期校正 {id: 日期}，手机页面会读取
RETENTION_DAYS = int(os.environ.get("RETENTION_DAYS", "30"))
USER_AGENT = "Mozilla/5.0 (compatible; paper-feed/1.0; personal RSS reader)"


# ---------- 订阅源配置 ----------

def load_feeds():
    """feeds.txt 每行:  名称 | RSS地址      (# 开头为注释)"""
    feeds = []
    if not FEEDS_PATH.exists():
        return feeds
    for line in FEEDS_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "|" not in line:
            continue
        name, url = (p.strip() for p in line.split("|", 1))
        if name and url:
            feeds.append((name, url))
    return feeds


# ---------- RSS / Atom 解析 ----------

INLINE_RE = re.compile(r"</?(sub|sup|i|b|em|strong|span|math|mi|mn|mo|mrow|msub|msup)\b[^>]*>", re.I)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+")


def clean(text):
    if not text:
        return ""
    text = html.unescape(text)
    text = html.unescape(TAG_RE.sub(" ", INLINE_RE.sub("", text)))
    return WS_RE.sub(" ", text).strip()


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def norm_date(raw):
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(raw).date().isoformat()
    except (TypeError, ValueError):
        return raw[:10]


ARXIV_TZ = ZoneInfo("America/New_York")


def arxiv_listing_date(raw):
    """arXiv 查询接口只给投稿时间，按 arXiv 的公布规则推算它出现在哪天的列表里：
    美东时间工作日 14:00 截稿，截稿后的下一个工作日的列表（当晚 20:00 公布）。
    节假日不公布时会推算偏早，之后 RSS 看到这篇时会按官方日期校正（见 fixes.json）。"""
    try:
        t = datetime.fromisoformat(raw.strip().replace("Z", "+00:00")).astimezone(ARXIV_TZ)
    except ValueError:
        return norm_date(raw)
    d = t.date()
    if t.hour >= 14:
        d += timedelta(days=1)
    while d.weekday() >= 5:      # 截稿日落在周末，顺延到周一
        d += timedelta(days=1)
    d += timedelta(days=1)       # 列表日期是截稿日的下一个工作日
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


def doi_from_link(link):
    """有些源不单独给 DOI，但能从链接里推出来（用于去重和导出）。"""
    if "arxiv.org" in link:
        return ""
    m = re.search(r"(10\.\d{4,9}/[^\s?#]+)", link)
    if m:
        return m.group(1).rstrip("/")
    m = re.search(r"nature\.com/articles/([\w.-]+)", link)
    if m:
        return "10.1038/" + m.group(1)
    m = re.search(r"quantum-journal\.org/papers/(q-[\d-]+\d)", link)
    if m:
        return "10.22331/" + m.group(1)
    return ""


def fetch_crossref(issn):
    """没有 RSS 的期刊：用 Crossref 按 ISSN 查最近登记的论文。feeds.txt 里写 crossref:ISSN"""
    url = ("https://api.crossref.org/journals/%s/works?sort=created&order=desc&rows=60"
           "&select=DOI,title,author,created,abstract,type" % issn)
    data = json.loads(fetch_url(url))
    items = []
    for it in data["message"]["items"]:
        title = clean((it.get("title") or [""])[0])
        doi = it.get("DOI", "")
        if not title or not doi or it.get("type", "journal-article") != "journal-article":
            continue
        authors = ", ".join(
            " ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name", "")
            for a in it.get("author", []))
        items.append({
            "title": title,
            "link": "https://doi.org/" + doi,
            "abstract": re.sub(r"^Abstract\s*", "", clean(it.get("abstract", ""))),
            "authors": authors,
            "published": (it.get("created", {}).get("date-time") or "")[:10],
            "doi": doi,
            "key": "doi:" + doi.lower(),
        })
    return items


def fetch_crossref_recent(issn, days=7):
    """按出版日期查最近几天上线的论文。feeds.txt 里写 crossref-pub:ISSN
    用作 RSS 的备份：APS 的 RSS 每期只放一部分论文，漏掉的从这里补上（Crossref 一般没有摘要）。
    不能按登记时间查：APS 往往提前几周登记 DOI，论文上线时它早已排到后面去了。"""
    today = datetime.now(timezone.utc).date()
    url = ("https://api.crossref.org/journals/%s/works?filter=from-pub-date:%s,until-pub-date:%s"
           "&sort=published&order=desc&rows=1000&select=DOI,title,author,issued,abstract,type,volume,article-number"
           % (issn, today - timedelta(days=days), today))
    data = json.loads(fetch_url(url))
    items = []
    for it in data["message"]["items"]:
        title = clean((it.get("title") or [""])[0])
        doi = it.get("DOI", "")
        if not title or not doi or it.get("type", "journal-article") != "journal-article":
            continue
        authors = ", ".join(
            " ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name", "")
            for a in it.get("author", []))
        parts = (it.get("issued", {}).get("date-parts") or [[]])[0]
        items.append({
            "title": title,
            "link": "https://doi.org/" + doi,
            "abstract": re.sub(r"^Abstract\s*", "", clean(it.get("abstract", ""))),
            "authors": authors,
            "published": "-".join("%02d" % x for x in parts),
            "doi": doi,
            "key": "doi:" + doi.lower(),
            # APS 在论文被接收时就登记 DOI，这时还没有卷号；正式发表后才有卷号 / 文章号
            "accepted_only": not (it.get("volume") or it.get("article-number")),
        })
    return items


def fetch_items(url):
    if url.lower().startswith("crossref-pub:"):
        return fetch_crossref_recent(url.split(":", 1)[1].strip())
    if url.lower().startswith("crossref:"):
        return fetch_crossref(url.split(":", 1)[1].strip())
    return parse_feed(fetch_url(url))


def parse_feed(data):
    root = ET.fromstring(data)
    items = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        f = {"title": "", "link": "", "desc": "", "content": "", "authors": [],
             "date": "", "rawdate": "", "doi": "", "announce": ""}
        for ch in el:
            name = local(ch.tag)
            text = (ch.text or "").strip()
            if name == "title":
                f["title"] = clean(text)
            elif name == "link":
                href = ch.get("href")
                if href:
                    if ch.get("rel", "alternate") == "alternate" or not f["link"]:
                        f["link"] = href
                elif text:
                    f["link"] = text
            elif name in ("description", "summary"):
                f["desc"] = "".join(ch.itertext()).strip()  # 有的源在这里直接嵌了 HTML 标签
            elif name in ("encoded", "content"):
                f["content"] = "".join(ch.itertext()).strip()
            elif name == "creator":
                if text:
                    f["authors"].append(clean(text))
            elif name == "author":
                nm = next((g.text for g in ch if local(g.tag) == "name" and g.text), text)
                if nm:
                    f["authors"].append(clean(nm))
            elif name in ("date", "pubDate", "published", "updated"):
                if text and (not f["date"] or name in ("date", "published")):
                    f["date"] = norm_date(text)
                    f["rawdate"] = text
            elif name == "doi":
                f["doi"] = text
            elif name == "identifier" and not f["doi"]:
                m = DOI_RE.search(text)
                if m and "doi" in text.lower():
                    f["doi"] = m.group(0)
            elif name == "announce_type":
                f["announce"] = text
        if not f["title"] or not f["link"]:
            continue
        # arXiv: 跳过旧论文的版本更新，只保留新投稿和交叉列表
        if f["announce"].startswith("replace"):
            continue
        # APS 摘要开头重复了作者；Nature 摘要开头是 "期刊名, Published online: ...; doi:..."
        abstract = clean(f["desc"] or f["content"])
        prefix = "Author(s): " + ", ".join(f["authors"])
        if f["authors"] and abstract.startswith(prefix):
            abstract = abstract[len(prefix):].strip()
        abstract = re.sub(r"^arXiv:\S+ Announce Type: \S+\s*Abstract:\s*", "", abstract)
        abstract = re.sub(r"^[^,;]{2,60}, Published online: [^;]{5,30}; doi:\S+\s*", "", abstract)
        if not f["doi"]:
            f["doi"] = doi_from_link(f["link"])
        f["doi"] = re.sub(r"^doi:\s*", "", f["doi"], flags=re.I)
        # arXiv：RSS 和查询接口给的链接写法不同（有无 v1 后缀），统一成同一个标识，避免重复；
        # 条目里的 DOI 是它后来发表的期刊版本的，不能拿来当这篇预印本的标识
        arxiv = re.search(r"arxiv\.org/abs/(.+?)(v\d+)?$", f["link"])
        if arxiv:
            f["link"] = "https://arxiv.org/abs/" + arxiv.group(1)
            f["doi"] = ""
            # 显示公布日期：RSS 给的就是当天列表的日期；查询接口给的是投稿时间，要推算
            if not f["announce"]:
                f["date"] = arxiv_listing_date(f["rawdate"])
        items.append({
            "title": f["title"],
            "link": f["link"],
            "abstract": abstract,
            "authors": ", ".join(f["authors"]),
            "published": f["date"],
            "doi": f["doi"],
            "key": ("doi:" + f["doi"].lower()) if f["doi"] else
                   ("arxiv:" + arxiv.group(1)) if arxiv else f["link"],
            "official_date": bool(arxiv and f["announce"]),   # arXiv RSS：官方公布日期，可用来校正
        })
    return items


# ---------- 抓取 ----------

def fetch_url(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=45) as r:
        return r.read()


# ---------- 主流程 ----------

def paper_id(key):
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:14]


def apply_fixes(new_fixes, keep_files):
    """把日期校正写进云端的批次文件，并合并到 fixes.json（手机上已经取过的论文靠它改日期）。"""
    try:
        fixes = json.loads(FIXES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        fixes = {}
    fixes.update(new_fixes)
    alive = set()
    for f in BATCH_DIR.glob("*.json"):
        if f.name not in keep_files:
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        changed = False
        for p in data:
            alive.add(p["id"])
            d = fixes.get(p["id"])
            if d and p.get("published") != d:
                p["published"] = d
                changed = True
        if changed:
            f.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    fixes = {k: v for k, v in sorted(fixes.items()) if k in alive}  # 批次过期了，校正也不用留
    FIXES_PATH.write_text(json.dumps(fixes, ensure_ascii=False, indent=0), encoding="utf-8")
    return len(new_fixes)


def main():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    stamp = now.strftime("%Y-%m-%dT%H-%M-%SZ")
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    seen = set(SEEN_PATH.read_text(encoding="utf-8").split("\n")) if SEEN_PATH.exists() else set()
    seen.discard("")
    try:
        index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {"batches": []}

    feeds = load_feeds()
    papers, new_keys, status, fixes = [], [], [], {}
    has_recent = set()   # 这次有正式发表（recent）结果的期刊名
    links = []           # link: 类型的期刊，不抓取，手机上每天显示一张链接卡片
    for name, url in feeds:
        if url.lower().startswith("link:"):
            links.append({"name": name, "url": url.split(":", 1)[1].strip()})
            continue
        err, added = None, 0
        try:
            got = fetch_items(url)
            if not url.lower().startswith("crossref-pub:") and got:
                has_recent.add(name)
            for it in reversed(got):  # 源里最新的在前；倒序后，同一批里靠后的更新
                # 有 recent 结果的期刊不显示 accepted；没有 recent（比如 RSS 出错）才显示 accepted。
                # feeds.txt 里 RSS 那行要写在 crossref-pub 那行前面。
                if it.get("accepted_only") and name in has_recent:
                    continue
                if it["key"] in seen:
                    if it.get("official_date") and it["published"]:
                        fixes[paper_id(it["key"])] = it["published"]  # 以前按推算日期发出的，用官方日期校正
                    continue
                seen.add(it["key"])
                new_keys.append(it["key"])
                papers.append({
                    "id": paper_id(it["key"]), "source": name, "title": it["title"],
                    "authors": it["authors"], "abstract": it["abstract"], "link": it["link"],
                    "doi": it["doi"], "published": it["published"],
                })
                added += 1
        except Exception as e:  # 单个源失败不影响其他源
            err = "%s: %s" % (type(e).__name__, e)
        status.append({"name": name, "last_run": now_iso, "last_error": err, "last_new": added})
        print("%-44s +%d %s" % (name, added, err or ""), flush=True)
        time.sleep(1)  # 对服务器客气一点

    batches = index.get("batches", [])
    if papers:
        fname = stamp + ".json"
        (BATCH_DIR / fname).write_text(
            json.dumps(papers, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        batches.append({"file": fname, "time": now_iso, "count": len(papers)})
        with SEEN_PATH.open("a", encoding="utf-8") as f:
            f.write("".join(k + "\n" for k in new_keys))

    # 只保留最近 RETENTION_DAYS 天的批次
    cutoff = (now - timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    keep = [b for b in batches if b["time"] >= cutoff]
    keep_files = {b["file"] for b in keep}
    for f in BATCH_DIR.glob("*.json"):
        if f.name not in keep_files:
            f.unlink()

    apply_fixes(fixes, keep_files)
    # 撤回名单里的论文又被正式抓到了，就不再撤回
    try:
        drop = set(json.loads(DROP_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        drop = set()
    drop -= {p["id"] for p in papers}
    DROP_PATH.write_text(json.dumps(sorted(drop)), encoding="utf-8")

    INDEX_PATH.write_text(json.dumps({
        "updated": now_iso,
        "retention_days": RETENTION_DAYS,
        "order": [n for n, _ in feeds],
        "links": links,
        "feeds": status,
        "batches": keep,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print("新增 %d 篇，当前保留 %d 个批次" % (len(papers), len(keep)), flush=True)
    # 全部源都失败说明环境有问题，让这次运行显示为失败
    if feeds and all(s["last_error"] for s in status):
        sys.exit(1)


if __name__ == "__main__":
    main()
