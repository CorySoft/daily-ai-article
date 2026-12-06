"""S3: Write a 【免费额度观察】 article about the planned official free tier.

Reads output/free_plan.json + output/free_collected.json,
writes output/free_YYYY-MM-DD.md, free_images_meta.json, free_article.json.
Reuses write.py's markdown -> WeChat HTML renderer.
"""
import json
import os
import re
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))
import llm
from free_search import mark_featured, normalize_url
from util import FREE_ACCEPT_WORD_MIN, FREE_ACCEPT_WORD_MAX, FREE_TARGET_WORD_MIN, FREE_TARGET_WORD_MAX, is_complete
from util import recent_outputs, risk_verdict, slim_collected, style_issues
from util import material_corpus, ungrounded_claims
from util import word_count as wc
from write import extract_image_slots, markdown_to_html

STRUCTURES = [
    "先说这份额度到底能干什么 → 官方条款逐条拆（谁能用/给多少/多久）→ 与同类免费层对比 → 容易被忽略的限制 → 到期后怎么选 → 一句可执行的判断",
    "从一个真实开发场景切入 → 为什么这次的免费层值得看 → 额度与资格核对 → 隐性成本与边界 → 什么时候别折腾 → 行动清单",
    "厂商为什么现在给免费层（商业动机）→ 条款里藏着的条件 → 和上一版免费层的变化 → 真实可用的上限 → 适合谁、不适合谁",
    "先给结论（值不值得花时间）→ 证据：官方数字与期限 → 限制逐项验证 → 与付费档的临界点 → 风险与合规提醒 → 下一步建议",
    "反直觉的切入点（免费层最贵的地方不是钱）→ 由此看厂商的获客逻辑 → 条款细节 → 读者实际能拿到什么 → 什么时候应该付费",
]


def structure_for(day):
    return STRUCTURES[int(day.strftime("%Y%m%d")) % len(STRUCTURES)]


WRITE_PROMPT = """你是资深公众号「免费额度观察」专栏作者。根据以下已核实的官方免费层策划，写一篇原创中文文章。

【策划】
{plan}

【检索素材】（仅作事实核对，不得照抄标题段落）
{collected}

【本轮结构】必须按这套骨架展开，不要退回「核心价值/快速上手/适用场景/结语」那类模板：
{structure}

【硬要求】
- 必须写清：额度数字、适用对象、有效期、官方条款链接、限制与坑；每条事实都能对应到【策划】或素材
- **所有数字必须来自【策划】的 quota/quota_quote/conditions 或素材原文**；不得自行推算、补充或改写，素材里没有的数字一律不写
- 只介绍厂商官方正常注册渠道；**禁止**出现批量注册、接码、养号、共享/合租账号、虚构身份、绕过地区限制等操作建议
- 标题与正文用「免费额度 / 免费层 / 官方试用」这类中性表述，不要写「薅羊毛」「免费领会员」这类词
- 无法核实的信息不得写成事实；素材冲突时在正文说明
- 原创表达，不复述官方通稿，每章都要推进新信息或新判断
- 填充语黑名单（全文合计 ≤2 次）：想象一下、值得注意的是、让我们、综上所述、首先，/其次，/最后， 三连式
- 篇幅：**全文严格控制在 {wmin}~{wmax} 字**（低于 {amin} 或超过 {amax} 判失败）

【排版要求】
1. 每个核心章节用 `##` 小标题（具体、有信息量，禁用「结语」「总结」「展望」「思考」「引言」），结尾也要有具体论断
2. 多用排版标记：**加粗**关键判断、>引用条款或数字、- 列要点
3. 标注 2~3 张配图位，格式：`![配图描述：一句话说明画面内容]`
   - 描述必须可绘制（物体/场景/材质/光影），不要写截图、界面、Logo、带字屏幕、二维码、按钮
4. 标题第一行用 `#`，其后空一行接正文；结尾附官方条款链接

【输出格式】
第一行：标题，以 # 开头
第二行起：正文 Markdown"""


def main():
    with open("output/free_plan.json", encoding="utf-8") as f:
        plan = json.load(f)
    try:
        with open("output/free_collected.json", encoding="utf-8") as f:
            collected = json.load(f)
    except OSError:
        collected = {}
    corpus = material_corpus(collected)

    offer = plan.get("offer") or {}
    official_url = str(offer.get("official_url") or "")
    hard, _ = risk_verdict(
        [offer.get("name", ""), offer.get("provider", ""), official_url,
         plan.get("source_title", ""), plan.get("source_url", "")],
        [plan.get("topic", ""), plan.get("angle", ""), plan.get("core_view", "")],
        True)
    if hard:
        # 跟 git_write 一样：失败也要记账，否则明天还会选中同一个条款原地再炸
        mark_featured(official_url or plan.get("source_url"))
        print(f"ERROR: 选题命中内容安全红线 {hard}，拒绝成稿并已记入 free_featured", file=sys.stderr)
        sys.exit(1)

    base_prompt = WRITE_PROMPT.format(
        plan=json.dumps(plan, ensure_ascii=False)[:4000],
        collected=slim_collected(collected, max_chars=12000, max_items=6, excerpt_len=900)[:12000],
        structure=structure_for(date.today()),
        wmin=FREE_TARGET_WORD_MIN, wmax=FREE_TARGET_WORD_MAX,
        amin=FREE_ACCEPT_WORD_MIN, amax=FREE_ACCEPT_WORD_MAX,
    )

    recent_md, recent_titles = recent_outputs(days=5, kind="free")
    max_attempts = 3
    attempts = []
    for attempt in range(max_attempts):
        prompt = base_prompt
        if attempt > 0:
            prev = attempts[-1]
            if not prev["complete"]:
                # 关键：不能对「截断」的稿子说「压字数」，那只会让模型把结尾删得更狠
                fix = (f"上次 {prev['wc']} 字，但文章在结尾处被截断了。请重写一篇**完整**文章："
                       "至少 3 个 ## 章节，最后一段必须是带句号的判断；不要用删段落的办法收尾。")
            elif prev["wc"] > FREE_ACCEPT_WORD_MAX:
                fix = (f"上次 {prev['wc']} 字，超长了：压回 {FREE_TARGET_WORD_MIN}~{FREE_TARGET_WORD_MAX} 字，"
                       "删掉重复论证，但必须保留完整结尾。")
            elif prev["wc"] < FREE_ACCEPT_WORD_MIN:
                fix = (f"上次 {prev['wc']} 字，太短了：扩到 {FREE_TARGET_WORD_MIN}~{FREE_TARGET_WORD_MAX} 字，"
                       "补事实、数据和推演，不要重复同一句话。")
            else:
                fix = (f"上次 {prev['wc']} 字，长度与结构已达标；这次保持完整体量，"
                       "只修正下面这些问题。")
            prompt += "\n\n【上次生成不合格】" + fix
            if prev["problems"]:
                prompt += " 另：" + "；".join(prev["problems"])
            if prev["missing"]:
                prompt += (" 另外这些数字在当日素材里找不到，必须删除或换成素材里的数字："
                           + "、".join(prev["missing"]))
            prompt += " 保留所有 ## 小标题、加粗、列表、引用和 2~3 个配图位；正文中须内嵌官方条款 URL。"

        article = llm.chat([{"role": "user", "content": prompt}], temperature=0.8, max_tokens=8192).strip()
        last_wc = wc(article)
        problems = style_issues(article, recent_md, recent_titles)
        complete = is_complete(article)
        in_range = FREE_ACCEPT_WORD_MIN <= last_wc <= FREE_ACCEPT_WORD_MAX
        missing = ungrounded_claims(article, corpus)
        sections = len(re.findall(r"^## ", article, re.MULTILINE))
        attempts.append({"article": article, "wc": last_wc, "problems": problems,
                         "complete": complete, "in_range": in_range, "sections": sections,
                         "missing": missing})
        print(f"write attempt {attempt+1}/{max_attempts}: {last_wc} chars"
              f" | complete={complete} | in_range={in_range} | ## sections={sections}"
              + (f" | 排版问题: {'；'.join(problems)}" if problems else "")
              + (f" | 无出处数字: {'、'.join(missing)}" if missing else ""))
        if in_range and complete and not problems and not missing:
            break
        if attempt < max_attempts - 1:
            print("  引用/截断/字数/排版/数字出处不合格，重试中...")

    # 回退到「长度达标、完整、数字有出处」的最好一版：后面某次重试变差时，不要丢掉已合格的稿子
    best = next((a for a in attempts
                 if a["in_range"] and a["complete"] and not a["missing"]), None)
    if best:
        article, last_wc, problems, missing = (best["article"], best["wc"],
                                               best["problems"], best["missing"])
    in_range = FREE_ACCEPT_WORD_MIN <= last_wc <= FREE_ACCEPT_WORD_MAX
    complete = is_complete(article)
    missing = ungrounded_claims(article, corpus)
    if not (in_range and complete and not missing):
        tail = (article or "")[-160:]
        print(f"ERROR: {max_attempts} attempts, word count {last_wc} "
              f"(need {FREE_ACCEPT_WORD_MIN}~{FREE_ACCEPT_WORD_MAX}), in_range={in_range}, "
              f"complete={complete}, ungrounded={missing}, "
              f"## sections={attempts[-1]['sections'] if attempts else 0}, "
              f"tail={tail!r}, aborting", file=sys.stderr)
        sys.exit(1)
    if problems:
        print(f"WARNING: 排版仍雷同，未再重试以免耽误发布: {'；'.join(problems)}", file=sys.stderr)

    lines = article.splitlines()
    if lines and lines[0].lstrip().startswith("#"):
        title = lines[0].lstrip().lstrip("#").strip()
        body = "\n".join(lines[1:]).strip()
    else:
        title = f"免费额度 | {plan.get('topic', 'Unknown')}"
        body = article

    if "免费额度" not in title:
        title = f"免费额度 | {title}"

    hard, _ = risk_verdict([offer.get("name", ""), official_url], [title], True)
    if hard:
        mark_featured(official_url or plan.get("source_url"))
        print(f"ERROR: 成稿标题命中内容安全红线 {hard}，拒绝发布：{title}", file=sys.stderr)
        sys.exit(1)

    os.makedirs("output", exist_ok=True)
    md_path = f"output/free_{date.today()}.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(article)

    image_slots = extract_image_slots(body)
    with open("output/free_images_meta.json", "w", encoding="utf-8") as f:
        json.dump(image_slots, f, ensure_ascii=False, indent=2)

    articles = {
        "title": title,
        "author": os.environ.get("ARTICLE_AUTHOR", "CorySoft"),
        "digest": f"免费额度观察 | {plan.get('topic', '')}",
        "content": markdown_to_html(body),
        "need_open_comment": 1,
        "only_fans_can_comment": 0,
    }
    with open("output/free_article.json", "w", encoding="utf-8") as f:
        json.dump({"draft": True, "articles": [articles]}, f, ensure_ascii=False, indent=2)

    mark_featured(official_url or plan.get("source_url") or "")
    if normalize_url(official_url) != normalize_url(plan.get("source_url")):
        # 条款页与来源页不同也一并记账，避免明天从另一条素材再选中同一家
        mark_featured(plan.get("source_url") or "")

    print(f"article written: {md_path} | payload: output/free_article.json | images: {len(image_slots)}")
    print(f"  title: {title}")


if __name__ == "__main__":
    main()
