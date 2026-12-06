"""S1: Collect currently-available *official* free-tier offers.

Three independent sources, so the line still works without a Brave key:
  1. SEED_OFFERS   -- hand-picked official pricing / free-tier pages
  2. free-for-dev  -- a maintained curated list; only official-looking vendor links
  3. Hacker News   -- fresh "free tier / free credits" stories (optional enrichment)

Only pages that actually load are forwarded (and their text is attached as
`full_text`, which slim_collected turns into an excerpt for the planner), so the
article is based on the vendor page rather than on the model's memory.

This column reports official free quotas -- it never teaches batch registration /
SMS-code farming / account sharing, which the project's content red lines forbid.

Reads env SEARCH_API_KEY (Brave, optional) and FREE_SEARCH_TOPICS.
Outputs output/free_collected.json.
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, timedelta

import search as websearch
from util import risk_flags

# 只认厂商自己的域名：转载/聚合/"免费领取"落地页一律不进候选
OFFICIAL_HOSTS = (
    "openai.com", "anthropic.com", "google.com", "ai.google.dev", "deepmind.google",
    "microsoft.com", "azure.microsoft.com", "github.com", "huggingface.co",
    "groq.com", "together.ai", "fireworks.ai", "cohere.com", "mistral.ai",
    "deepseek.com", "moonshot.cn", "bigmodel.cn", "qwen.ai", "alibabacloud.com",
    "aliyun.com", "cloud.google.com", "aws.amazon.com", "oracle.com",
    "cloudflare.com", "vercel.com", "netlify.com", "render.com", "fly.io",
    "railway.app", "supabase.com", "neon.tech", "planetscale.com",
    "mongodb.com", "redis.io", "convex.dev", "replit.com", "glitch.com",
    "ngrok.com", "zeromq.org", "hetzner.com", "ovhcloud.com", "contabo.com",
    "digitalocean.com", "linode.com", "scaleway.com", "oraclecloud.com",
    "twilio.com", "syniverse.com", "telnyx.com", "plivo.com", "sinch.com",
    "botpress.com", "flowiseai.com", "n8n.io", "make.com", "zapier.com",
    "perplexity.ai", "manus.im", "notion.so",
)

# 免费层的语义信号：没有它就只是普通产品页，不是「羊毛」线索
FREE_SIGNAL = re.compile(r"free|免费|gratis|0\s*元|不花钱|credits?|trial", re.IGNORECASE)
# 现有 RISK_PATTERNS 之外的灰产变体：这一栏只报官方额度，不教绕过手段
GREY_PATTERNS = re.compile(
    r"羊毛党?|接码|养号|批量注册|卡商|免税卡|代挂|刷单|共享账号|合租账号|拼车账号|"
    r"免费领(?:取)?(?:会员|账号)|试用号交易|trial[-\s]?abuse|"
    r"free[-\s]?trial[-\s]?(?:script|auto|bot)",
    re.IGNORECASE,
)

# 清单来源里出现这些域名时不是厂商条款页，直接丢弃
NON_OFFICIAL_HOSTS = (
    "github.com", "raw.githubusercontent.com", "gist.github.com", "medium.com",
    "dev.to", "youtube.com", "youtu.be", "twitter.com", "x.com", "reddit.com",
    "facebook.com", "linkedin.com", "news.ycombinator.com", "producthunt.com",
    "trackawesomelist.com", "awesome.re", "wikipedia.org",
)

MAX_AGE_DAYS = 30
MIN_CANDIDATES = 3
MAX_CANDIDATES = 18
MAX_ENRICH = 12
FEATURED_PATH = "output/free_featured.json"

CATEGORIES = [
    ("token", "free API credits official free tier LLM tokens"),
    ("agent", "official free AI agent plan free tier assistant"),
    ("cloud", "official free cloud tier free credits sign up"),
    ("vps", "official free VPS free tier virtual machine always free"),
    ("phone", "official free virtual phone number trial developer"),
]

# 手工维护的官方入口：不依赖搜索 key，保证每天至少有可核实的候选
SEED_OFFERS = [
    # token / API 额度
    ("OpenAI API 定价与免费试用额度", "https://openai.com/api/pricing/", "token", "OpenAI"),
    ("Anthropic Claude API 免费额度与价格", "https://www.anthropic.com/pricing", "token", "Anthropic"),
    ("Google AI Studio / Gemini API 免费层", "https://ai.google.dev/pricing", "token", "Google"),
    ("Groq API 免费层速率限制", "https://console.groq.com/docs/rate-limits", "token", "Groq"),
    ("Mistral API 免费试用", "https://mistral.ai/pricing", "token", "Mistral"),
    ("Cohere API 免费试用额度", "https://cohere.com/pricing", "token", "Cohere"),
    ("DeepSeek API 定价与免费额度", "https://api-docs.deepseek.com/quick_start/pricing", "token", "DeepSeek"),
    ("Hugging Face 免费 Inference 额度", "https://huggingface.co/pricing", "token", "Hugging Face"),
    # 免费智能体 / 自动化
    ("ChatGPT 免费版功能", "https://openai.com/chatgpt/pricing/", "agent", "OpenAI"),
    ("Gemini 免费版", "https://gemini.google.com/", "agent", "Google"),
    ("Microsoft Copilot 免费版", "https://www.microsoft.com/en-us/microsoft-copilot", "agent", "Microsoft"),
    ("n8n 自动化免费层", "https://n8n.io/pricing/", "agent", "n8n"),
    ("Make 自动化免费层", "https://www.make.com/en/pricing", "agent", "Make"),
    ("Zapier 免费计划", "https://zapier.com/pricing", "agent", "Zapier"),
    # 云服务
    ("Google Cloud 免费层", "https://cloud.google.com/free", "cloud", "Google Cloud"),
    ("AWS Free Tier", "https://aws.amazon.com/free/", "cloud", "AWS"),
    ("Oracle Cloud Always Free", "https://www.oracle.com/cloud/free/", "cloud", "Oracle"),
    ("Azure 免费服务", "https://azure.microsoft.com/en-us/pricing/free-services/", "cloud", "Microsoft Azure"),
    ("Cloudflare 免费计划", "https://www.cloudflare.com/plans/", "cloud", "Cloudflare"),
    ("Vercel Hobby 免费计划", "https://vercel.com/pricing", "cloud", "Vercel"),
    ("Netlify 免费计划", "https://www.netlify.com/pricing/", "cloud", "Netlify"),
    ("Render 免费层", "https://render.com/pricing", "cloud", "Render"),
    ("Supabase 免费层", "https://supabase.com/pricing", "cloud", "Supabase"),
    # 免费 VPS / 计算额度
    ("Google Cloud 免费 e2-micro", "https://cloud.google.com/free/docs/free-cloud-features", "vps", "Google Cloud"),
    ("Fly.io 免费额度", "https://fly.io/docs/about/pricing/", "vps", "Fly.io"),
    ("Railway 免费试用", "https://railway.app/pricing", "vps", "Railway"),
    # 官方试用号码 / 短信额度（不是接码平台）
    ("Twilio 免费试用号码与额度", "https://www.twilio.com/try-twilio", "phone", "Twilio"),
    ("Telnyx 免费试用", "https://telnyx.com/pricing", "phone", "Telnyx"),
    ("Plivo 免费试用", "https://www.plivo.com/pricing/", "phone", "Plivo"),
    ("Sinch 短信免费试用", "https://www.sinch.com/products/apis/sms/", "phone", "Sinch"),
]

LIST_SOURCES = [
    ("free-for-dev", "https://raw.githubusercontent.com/ripienaar/free-for-dev/master/README.md"),
]

ENTRY_RE = re.compile(r"^\s*[-*]\s*\[([^\]]+)\]\((https?://[^)\s]+)\)\s*(?:[-–—:]\s*)?(.*)$")
SECTION_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")


def normalize_url(url):
    """稳定去重键：忽略 scheme / 末尾斜杠 / 查询串，保留域名与路径。"""
    if not url:
        return ""
    p = urllib.parse.urlparse(url.strip())
    host = (p.hostname or "").lower()
    path = re.sub(r"/+$", "", p.path.lower())
    return f"{host}{path}"


def is_official(url):
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in OFFICIAL_HOSTS)


def _days_old(item):
    pd = str(item.get("pub_date") or "")[:10]
    if pd:
        try:
            return (date.today() - date.fromisoformat(pd)).days
        except ValueError:
            pass
    age = item.get("age_hours")
    if isinstance(age, (int, float)):
        return age / 24
    return None


def gate(item, allow_unlisted=False):
    """单条免费额度候选的硬门槛。纯函数，离线可测。

    allow_unlisted=True 用于 curated list：域名可以不在白名单里，但必须
    不是聚合站/社区，且仍然过风险词与灰产词。
    """
    url = str(item.get("url") or "")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return False, "非 HTTPS 官方链接"
    host = (parsed.hostname or "").lower()
    if allow_unlisted:
        if any(host == d or host.endswith("." + d) for d in NON_OFFICIAL_HOSTS):
            return False, "聚合站/社区链接"
    elif not is_official(url):
        return False, "非官方域名"
    if host == "github.com" and len([p for p in parsed.path.split("/") if p]) > 1:
        return False, "GitHub 仓库页不是官方条款页"
    if not str(item.get("title") or "").strip():
        return False, "无标题"
    text = " ".join(str(item.get(k) or "") for k in ("title", "description", "section", "url"))
    if not allow_unlisted and not FREE_SIGNAL.search(text):
        return False, "无免费层信号"
    # URL 单独传：risk_flags 对 URL 跳过「仿冒品牌」路径段判定，
    # 否则 /chatgpt/pricing 这类厂商自有路径会被误杀。
    risky = risk_flags(
        " ".join(str(item.get(k) or "") for k in ("title", "description", "section")),
        url,
    )
    if risky:
        return False, "risk " + "/".join(risky)
    if GREY_PATTERNS.search(text):
        return False, "灰产手法"
    days = _days_old(item)
    if days is not None and days > MAX_AGE_DAYS:
        return False, f"过期（{days:.0f}天）"
    return True, ""


def load_featured():
    if not os.path.exists(FEATURED_PATH):
        return set()
    with open(FEATURED_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return {normalize_url(item.get("url")) for item in data if item.get("url")}


def mark_featured(url):
    """写过的额度记一笔，避免明天同一家再上一次。"""
    key = normalize_url(url)
    if not key:
        return
    items = []
    if os.path.exists(FEATURED_PATH):
        with open(FEATURED_PATH, encoding="utf-8") as f:
            items = json.load(f)
    if all(normalize_url(i.get("url")) != key for i in items):
        items.append({"url": url, "date": date.today().isoformat()})
        with open(FEATURED_PATH, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)


def _hn(query, count=8):
    """HN Algolia，免密钥；热度分用作排序信号。"""
    url = "https://hn.algolia.com/api/v1/search_by_date?" + urllib.parse.urlencode({
        "query": query, "tags": "story", "hitsPerPage": count,
    })
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 DailyAI/1.0"})
    results = []
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    for hit in data.get("hits", []):
        if not hit.get("url"):
            continue
        created = hit.get("created_at") or ""
        results.append({
            "title": hit.get("title") or "",
            "url": hit["url"],
            "description": hit.get("story_text") or hit.get("title") or "",
            "source": "Hacker News",
            "hotness": hit.get("points") or 0,
            "pub_date": created[:10],
            "age_hours": None,
        })
    return results


def _brave(query, api_key, count=10):
    results = []
    for item in websearch.brave_search(query, api_key, count=count):
        if not item.get("url"):
            continue
        age = str(item.get("age") or "")
        m = re.search(r"(\d+)\s*(hour|day|week|month|year)s?\s*ago", age, re.IGNORECASE)
        age_hours = None
        if m:
            n, unit = int(m.group(1)), m.group(2).lower()
            factor = {"hour": 1, "day": 24, "week": 168, "month": 720, "year": 8760}[unit]
            age_hours = n * factor
        results.append({
            "title": item.get("title") or "",
            "url": item["url"],
            "description": item.get("description") or "",
            "source": "Brave",
            "hotness": 0,
            "age_hours": age_hours,
            "pub_date": (date.today() - timedelta(days=int(age_hours / 24))).isoformat() if age_hours else "",
        })
    return results


def _seed_items():
    items, seen = [], set()
    for title, url, category, provider in SEED_OFFERS:
        key = normalize_url(url)
        if key in seen:
            continue
        seen.add(key)
        item = {
            "title": title, "url": url, "description": f"{provider} 官方免费层/免费额度",
            "source": "Official seed", "hotness": 0, "pub_date": "", "category": category,
        }
        ok, _ = gate(item)
        if ok:
            items.append(item)
    return items


def _category_for_section(section):
    s = (section or "").lower()
    if any(k in s for k in ("phone", "sms", "telephony")):
        return "phone"
    if "vps" in s or "virtual machine" in s:
        return "vps"
    if "api" in s:
        return "token"
    if re.search(r"\bai\b|\bml\b|machine learning|generative|agent", s):
        return "agent"
    if any(k in s for k in ("cloud", "paas", "iaas", "hosting", "serverless", "edge")):
        return "cloud"
    return None


def _list_items(text, source_name="curated list"):
    items, seen = [], set()
    section = ""
    for line in text.splitlines():
        m = SECTION_RE.match(line)
        if m:
            section = m.group(2).strip()
            continue
        m = ENTRY_RE.match(line)
        if not m:
            continue
        name, url, desc = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        if "badge" in name.lower() or len(name) < 2:
            continue
        category = _category_for_section(section)
        if not category:
            continue
        key = normalize_url(url)
        if not key or key in seen:
            continue
        seen.add(key)
        item = {
            "title": name, "url": url, "description": desc[:220], "section": section,
            "source": source_name, "hotness": 0, "pub_date": "", "category": category,
        }
        ok, _ = gate(item, allow_unlisted=True)
        if ok:
            items.append(item)
    return items


def _fetch_text(url, timeout=10):
    html = websearch._get(url, timeout=timeout)
    if not websearch.HAS_BS4:
        return websearch.extract_content_from_html(html) or ""
    soup = websearch.BeautifulSoup(html, "html.parser")
    for s in soup(["script", "style", "nav", "footer", "aside", "header"]):
        s.decompose()
    # 定价/额度表是最关键的事实来源；search 的通用提取会过滤掉「30」「8,000」
    # 这类短单元格，导致模型只能看到模型名，看不到额度。这里先把表格按行拼出来。
    table_rows = []
    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            row = " | ".join(c for c in cells if c)
            if row:
                table_rows.append(row)
    text = soup.get_text(separator="\n", strip=True)
    parts = (["【表格】\n" + "\n".join(table_rows)] if table_rows else []) + [text]
    return "\n".join(parts)


QUOTA_HINT = re.compile(
    r"(free|免费|trial|试用|credits?|额度|limit|RPM|RPD|TPM|TPD|tokens?)", re.IGNORECASE)
_NUM_UNIT = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:GB|GiB|TB|TiB|MB|MiB|KB|vCPU|CPU|核|RPM|RPD|TPM|TPD|"
    r"tokens?|美元|元|%|天|日|个月|月|年|小时|分钟|次|台)", re.IGNORECASE)


def _quota_window(text, size=900, hint=""):
    """从正文里挑「免费/额度 + 数字」最密集的一段，避免 planner 只看到导航文案。

    2026-12-06 复盘：GCP 免费页的 Compute Engine 段落在第 3157 字符，
    旧逻辑只取第一处 free + 前 3000 字，模型根本看不到 30GB/1GB 的真实额度，
    于是照着记忆编出 3.75GB / 25GB / 900GB。现在按数字密度打分并保留 6000 字正文。
    """
    tokens = [t for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff-]+", hint or "")
              if len(t) >= 3]
    best, best_score, best_start = text[:size], -1, 0
    for m in QUOTA_HINT.finditer(text):
        start = max(0, m.start() - 240)
        window = text[start:start + size]
        if not re.search(r"\d", window):
            continue
        score = len(_NUM_UNIT.findall(window)) * 3 + window.count("免费") * 2
        for tok in tokens:
            # 越少见的标题词越能定位到正确段落：e2-micro 只出现几次，
            # 而 Cloud 在整个页面出现上百次，不能靠它把窗口带到 Cloud Run。
            if tok.lower() not in window.lower():
                continue
            count = text.lower().count(tok.lower())
            if 0 < count <= 15:
                score += (15 - count) * 20
        if score > best_score:
            best, best_score, best_start = window, score, start
    # 选中的窗口可能落在条款中段（例如 e2-micro 的 30GB/1GB 在上一行）。
    # 型号词（含数字或连字符）在前 600 字内出现过时，把窗口前移对齐到型号。
    for tok in tokens:
        if not re.search(r"[\d-]", tok):
            continue
        pos = text.lower().rfind(tok.lower(), 0, best_start)
        if pos >= 0 and best_start - pos <= 600:
            aligned = max(0, pos - 500)
            return text[aligned:aligned + size]
    return best


def enrich(item, timeout=10):
    """抓官方页正文，成功才挂 full_text；失败保留元数据，不阻断流水线。"""
    if item.get("full_text"):
        return item
    try:
        text = _fetch_text(item["url"], timeout=timeout)
    except Exception as e:
        print(f"  [fetch] {normalize_url(item['url'])}: {e}")
        return item
    if len(text) >= 300:
        full = text[:6000]
        item["full_text"] = full
        excerpt = _quota_window(
            full, hint=str(item.get("title") or "") + " " + str(item.get("description") or ""))
        # 表格页的窗口可能落在表格中段；把表头一起带上，否则模型分不清
        # 30/1K/8K 分别是 RPM 还是 RPD/TPM。
        if full.startswith("【表格】"):
            lines = full.splitlines()
            header = lines[1] if len(lines) > 1 else ""
            if header and header not in excerpt:
                excerpt = "【表格】" + header + "\n" + excerpt
        item["quota_excerpt"] = excerpt
    return item


def _balanced_pick(items, limit):
    """按品类轮转取样，避免 18 条全是云服务、把 token/agent 挤掉。"""
    buckets = {}
    for it in items:
        buckets.setdefault(it.get("category") or "custom", []).append(it)
    for bucket in buckets.values():
        bucket.sort(key=lambda x: x.get("hotness") or 0, reverse=True)
    picked = []
    while len(picked) < limit and any(buckets.values()):
        for cat in list(buckets):
            if buckets[cat] and len(picked) < limit:
                picked.append(buckets[cat].pop(0))
    return picked


def collect(api_key=None):
    topics_env = os.environ.get("FREE_SEARCH_TOPICS") or os.environ.get("SEARCH_TOPICS") or ""
    topics = [t.strip() for t in topics_env.split("|") if t.strip()]
    sources = []

    seeds = _seed_items()
    print(f"  [seed] {len(seeds)} official free-tier pages")
    if seeds:
        sources.append({"query": "official-seed-catalog", "category": "seed", "results": seeds})

    for name, url in LIST_SOURCES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 DailyAI/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                text = r.read().decode("utf-8", "replace")
            found = _list_items(text, source_name=name)
            print(f"  [{name}] {len(found)} official-looking links")
            if found:
                sources.append({"query": name, "category": "list", "results": found})
        except Exception as e:
            print(f"  [{name}] failed: {e}")

    queries = [(cat, q) for cat, q in CATEGORIES] + [("custom", t) for t in topics[:5]]
    for category, query in queries:
        found = []
        if api_key:
            try:
                found += _brave(query, api_key)
            except Exception as e:
                print(f"  [Brave] '{query[:30]}' failed: {e}")
        try:
            found += _hn(query)
        except Exception as e:
            print(f"  [HN] '{query[:30]}' failed: {e}")

        kept, seen = [], set()
        for item in found:
            key = normalize_url(item.get("url"))
            if not key or key in seen:
                continue
            seen.add(key)
            ok, reason = gate(item)
            if not ok:
                if reason.startswith("risk") or "灰产" in reason:
                    print(f"  [skip] {key}: {reason}")
                continue
            item["category"] = category
            kept.append(item)
        print(f"  [{category}] {len(kept)}/{len(found)} official free-tier candidates")
        if kept:
            sources.append({"query": query, "category": category, "results": kept})
    return sources


def main():
    api_key = os.environ.get("SEARCH_API_KEY")
    os.makedirs("output", exist_ok=True)
    print(f"Brave API: {'on' if api_key else 'off (seed catalog + free-for-dev + HN)'}")

    sources = collect(api_key)
    featured = load_featured()
    all_items = []
    seen = set()
    for src in sources:
        for it in src["results"]:
            key = normalize_url(it.get("url"))
            if key and key not in seen:
                seen.add(key)
                all_items.append(it)
    fresh = [it for it in all_items if normalize_url(it.get("url")) not in featured]
    print(f"  candidates: {len(all_items)} total / {len(fresh)} not yet featured")

    if len(fresh) < MIN_CANDIDATES:
        print(f"ERROR: 只剩 {len(fresh)} 条通过官方域名/风险/时效门槛的候选（需 ≥{MIN_CANDIDATES}）",
              file=sys.stderr)
        sys.exit(1)

    items = _balanced_pick(fresh, MAX_CANDIDATES)
    for it in items[:MAX_ENRICH]:
        enrich(it)
    with_text = [it for it in items if it.get("full_text")]
    print(f"  enriched: {len(with_text)}/{min(len(items), MAX_ENRICH)} pages fetched")

    grouped = {}
    for it in items:
        grouped.setdefault(it.get("category") or "custom", []).append(it)
    out_sources = [{"query": f"{cat} offers", "category": cat, "results": group}
                   for cat, group in grouped.items()]
    output = {
        "date": date.today().isoformat(),
        "engine": "seed+free-for-dev+hn",
        "already_featured": len(featured),
        "total_candidates": len(all_items),
        "sources": out_sources,
    }
    with open("output/free_collected.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"selected pool: {len(items)} offers -> output/free_collected.json")
    for it in items[:8]:
        print(f"  {it['category']:6s} {it['title'][:56]} | {normalize_url(it['url'])}")


if __name__ == "__main__":
    main()
