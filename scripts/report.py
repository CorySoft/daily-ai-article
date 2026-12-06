import json
import os
import re
import sys
from datetime import date

from util import word_count, ACCEPT_WORD_MIN, ACCEPT_WORD_MAX, is_complete, risk_verdict
from util import FREE_ACCEPT_WORD_MIN, FREE_ACCEPT_WORD_MAX
from util import material_corpus, ungrounded_claims


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", default="", help="File prefix (e.g. 'git_' for git_plan.json)")
    args = parser.parse_args()
    prefix = args.prefix

    md_path = f"output/{prefix}{date.today()}.md"
    plan_path = f"output/{prefix}plan.json"
    article_path = f"output/{prefix}article.json"

    with open(md_path, encoding="utf-8") as f:
        md = f.read()
    with open(plan_path, encoding="utf-8") as f:
        plan = json.load(f)
    with open(article_path, encoding="utf-8") as f:
        article = json.load(f)

    wc = word_count(md)
    title = article["articles"][0]["title"]
    content = article["articles"][0].get("content", "")
    thumb = article["articles"][0].get("thumb_url", "")
    outline = plan.get("outline", [])
    sections = [l for l in md.splitlines() if l.lstrip().startswith("## ")]
    image_slots = len(re.findall(r'^!\[[^\]]*\]$', md, re.MULTILINE))
    has_source = bool(re.search(r"https?://", md))
    if not has_source:
        has_source = bool(re.search(r"https?://", content))
    has_pending = "IMAGESLOT_PENDING" in content
    thumb_ok = bool(thumb) and "$IMG_COMMIT" not in thumb

    # 免费额度线最后一道数字锚定：文章里带单位的数字必须能在当日素材里找到。
    # 2026-12-06 那篇把 30GB/1GB 写成 3.75GB/25GB/900GB，就是这一步缺失造成的。
    ungrounded = []
    if prefix.startswith("free"):
        collected_path = "output/free_collected.json"
        collected = {}
        if os.path.exists(collected_path):
            with open(collected_path, encoding="utf-8") as f:
                collected = json.load(f)
        ungrounded = ungrounded_claims(md, material_corpus(collected))

    # 内容安全：这是发进公众号草稿箱前的最后一道。
    # 「推荐一个项目」与「报道一件事」的口径不同：日更写供应链木马、写 CVE 是正当选题，
    # 但开源精选的标题里出现这些词，就说明我们准备让读者去用它们。
    repo = plan.get("repo", {}) or {}
    # 开源精选与免费额度都是「推荐读者去用」的栏目：任一红线命中都硬拦。
    # 日更只是报道一件事，「攻击/漏洞利用」才降为告警。
    recommend = prefix.startswith(("git", "free"))
    if prefix.startswith("free"):
        wl_min, wl_max = FREE_ACCEPT_WORD_MIN, FREE_ACCEPT_WORD_MAX
    else:
        wl_min, wl_max = ACCEPT_WORD_MIN, ACCEPT_WORD_MAX
    risky, soft = risk_verdict(
        [repo.get("full_name", ""), repo.get("description", ""),
         " ".join(repo.get("topics", []) or []),
         plan.get("source_title", ""), plan.get("source_url", "")],
        [title, plan.get("topic", ""), plan.get("angle", ""), plan.get("core_view", "")],
        recommend)
    if soft:
        print(f"NOTE: 编辑字段命中 {soft}（安全事件报道，非推荐对象），放行但记录")
    if risky:
        print(f"ERROR: 命中内容安全红线 {risky}（title={title!r} repo={repo.get('full_name') or '-'}）",
              file=sys.stderr)
        print("       确属误伤时请人工核对该稿后直接用 client 发布，不要放宽本门槛。", file=sys.stderr)
        sys.exit(1)

    checks = [
        (f"字数 {wl_min}~{wl_max}", wl_min <= wc <= wl_max),
        ("全文未被截断", is_complete(md)),
        ("有标题", bool(title)),
        ("章节 >= 3", len(sections) >= 3),
        ("正文含来源 URL", has_source),
        ("配图位 >= 1", image_slots >= 1),
        ("文章 JSON 生成", os.path.exists(article_path)),
        ("正文 Markdown 生成", os.path.exists(md_path)),
        ("配图槽已填充", not has_pending),
        ("封面 thumb_url 有效", thumb_ok),
    ]
    if prefix.startswith("free"):
        checks.append(("数字均有素材出处", not ungrounded))

    print("=" * 40)
    print(f"标题: {title}")
    print(f"字数: {wc}")
    print(f"章节数: {len(sections)}")
    print(f"策划章节: {len(outline)}")
    print(f"配图位: {image_slots}")
    print("-" * 40)
    for name, ok in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    if ungrounded:
        print(f"       无素材出处的数字: {'、'.join(ungrounded)}")

    report = {
        "date": str(date.today()),
        "title": title,
        "word_count": wc,
        "sections": sections,
        "core_view": plan.get("core_view"),
        "risk_flags": risky,
        "risk_notes": soft,
        "ungrounded_numbers": ungrounded,
        "checks": {name: ok for name, ok in checks},
        "all_pass": all(ok for _, ok in checks),
    }
    with open(f"output/{prefix}report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\nreport: output/{prefix}report.json  all_pass={report['all_pass']}")

    if not report["all_pass"]:
        print("ERROR: verification failed, aborting pipeline", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
