"""
《逃离塔科夫中文Wiki》官方资讯自动爬虫与 Discord Webhook 推播脚本

说明：
- 目标页面 https://www.eftarkov.com/official-news 为服务端渲染（SSR）的静态 HTML，
  因此直接使用轻量的 requests + BeautifulSoup4 即可完整抓取，无需启动浏览器。
- 若未来网站改为前端 JS 动态渲染（SPA）导致 div.news-feed 抓不到内容，
  可将 fetch_html() 改为使用 Playwright（sync_playwright -> page.goto -> page.content()）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

TARGET_URL = "https://www.eftarkov.com/official-news"
BASE_URL = "https://www.eftarkov.com"
DEFAULT_STATE_FILE = "last_seen.json"
MAX_STORED_URLS = 500
MAX_EMBED_DESCRIPTION = 4096

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# 预设排除不推播的官方账号（可通过环境变量 EXCLUDED_ACCOUNTS 覆盖，多个以逗号分隔）
DEFAULT_EXCLUDED_ACCOUNTS = "@tarkovarena"

# 依官方账号区分 Discord Embed 左侧边条颜色
ACCOUNT_COLORS = {
    "@nikgeneburn": 0xD97706,  # 琥珀金 (Nikita)
    "@tarkov": 0x78716C,       # 战术灰褐 (逃离塔科夫)
    "@tarkovarena": 0xDC2626,  # 竞技场红 (逃离塔科夫：竞技场)
}
DEFAULT_COLOR = 0xD97706


def fetch_html(url: str = TARGET_URL, timeout: int = 20) -> str:
    """抓取目标网页原始 HTML。"""
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def parse_article(article: Tag) -> dict[str, Any] | None:
    """解析单则 <article> 官方动态。"""
    # 1. 原始动态链接（作为唯一识别码用于防重复）
    meta_el = article.select_one("span.news-meta")
    if not meta_el:
        return None

    orig_link_el = meta_el.find("a", href=True)
    if not orig_link_el:
        return None
    original_url = orig_link_el["href"].strip()
    if not original_url:
        return None

    # 2. 发布时间
    time_span = meta_el.find("span")
    published_at = time_span.get_text(strip=True) if time_span else ""

    # 3. 账号名称、ID 与头像
    author_el = article.select_one("strong.news-author")
    author_name = ""
    author_handle = ""
    author_avatar = ""

    if author_el:
        avatar_img = author_el.find("img", src=True)
        if avatar_img:
            author_avatar = urljoin(BASE_URL, avatar_img["src"].strip())

        handle_span = author_el.find("span")
        if handle_span:
            author_handle = handle_span.get_text(strip=True)

        # 组合完整显示名称，例如 "逃离塔科夫：竞技场 @tarkovarena"
        full_author_text = " ".join(author_el.get_text(" ", strip=True).split())
        author_name = full_author_text
    else:
        author_name = "官方资讯"

    # 4. 简体中文内文（仅抓取 <article> 的直接子 <div>，严格排除 <details> 内的「查看原文」英文内容）
    content_parts: list[str] = []
    for child_div in article.find_all("div", recursive=False):
        style = (child_div.get("style") or "").replace(" ", "").lower()
        classes = child_div.get("class") or []
        if "news-media" in classes or "flex" in classes:
            continue
        if "pre-wrap" in style:
            text = child_div.get_text().strip()
            if text:
                content_parts.append(text)
    content = "\n\n".join(content_parts)

    # 5. 官方图片与视频 URL（去重并转为完整绝对路径）
    images: list[str] = []
    seen_images: set[str] = set()
    videos: list[str] = []
    seen_videos: set[str] = set()
    video_posters: list[str] = []
    seen_posters: set[str] = set()

    media_el = article.select_one("div.news-media")
    if media_el:
        for fig in media_el.select("figure"):
            img_tag = fig.select_one("img.news-image[src]") or fig.select_one("img[src]")
            link_tag = fig.select_one("a[href]")
            raw_url = ""
            if img_tag and img_tag.get("src"):
                raw_url = img_tag["src"].strip()
            elif link_tag and link_tag.get("href"):
                raw_url = link_tag["href"].strip()

            if raw_url:
                abs_url = urljoin(BASE_URL, raw_url)
                if abs_url not in seen_images:
                    seen_images.add(abs_url)
                    images.append(abs_url)

        for vid in media_el.select("video"):
            raw_vid = (vid.get("src") or "").strip()
            if not raw_vid:
                source_tag = vid.select_one("source[src]")
                if source_tag:
                    raw_vid = (source_tag.get("src") or "").strip()
            if raw_vid:
                abs_vid = urljoin(BASE_URL, raw_vid)
                if abs_vid not in seen_videos:
                    seen_videos.add(abs_vid)
                    videos.append(abs_vid)

            raw_poster = (vid.get("poster") or "").strip()
            if raw_poster:
                abs_poster = urljoin(BASE_URL, raw_poster)
                if abs_poster not in seen_posters:
                    seen_posters.add(abs_poster)
                    video_posters.append(abs_poster)

    return {
        "news_id": article.get("data-news-id") or original_url,
        "author_display": author_name,
        "author_handle": author_handle,
        "author_avatar": author_avatar,
        "published_at": published_at,
        "original_url": original_url,
        "content": content,
        "images": images,
        "videos": videos,
        "video_posters": video_posters,
    }


def parse_excluded_accounts(raw: str) -> set[str]:
    """解析要排除的官方账号 handle 集合（自动补上 @ 并转为小写）。"""
    excluded: set[str] = set()
    for part in re.split(r"[\r\n,]+", raw or ""):
        handle = part.strip().lower()
        if not handle:
            continue
        if not handle.startswith("@"):
            handle = f"@{handle}"
        excluded.add(handle)
    return excluded


def fetch_news(url: str = TARGET_URL, excluded_accounts: set[str] | None = None) -> list[dict[str, Any]]:
    """抓取并解析页面上所有官方动态（顺序为网页由上往下，即最新到最旧）。"""
    html = fetch_html(url)
    soup = BeautifulSoup(html, "html.parser")
    articles = soup.select("div.news-feed > article")
    if not articles:
        # 备选选择器，避免未来外层 class 调整
        articles = soup.select("article[data-news-id]")

    excluded = excluded_accounts or set()
    posts: list[dict[str, Any]] = []
    for article in articles:
        parsed = parse_article(article)
        if not parsed:
            continue
        if parsed["author_handle"].lower() in excluded:
            continue
        posts.append(parsed)
    return posts


def load_state(state_path: Path) -> dict[str, Any] | None:
    """读取已发送记录档；若不存在则返回 None。"""
    if not state_path.exists():
        return None
    with state_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("sent_urls"), list):
        return {"sent_urls": []}
    return data


def save_state(state_path: Path, sent_urls: list[str]) -> None:
    """保存已发送记录档，保留最近 MAX_STORED_URLS 笔记录。"""
    trimmed = sent_urls[-MAX_STORED_URLS:]
    payload = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sent_urls": trimmed,
    }
    state_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_discord_payload(post: dict[str, Any]) -> dict[str, Any]:
    """将动态转换为 Discord Webhook Embed 卡片格式（支持多图画廊与视频封面/链接）。"""
    original_url = post["original_url"]
    videos: list[str] = post.get("videos") or []

    link_parts: list[str] = []
    if len(videos) == 1:
        link_parts.append(f"[🎬 观看视频]({videos[0]})")
    elif len(videos) > 1:
        for i, v_url in enumerate(videos, start=1):
            link_parts.append(f"[🎬 观看视频 {i}]({v_url})")
    link_parts.append(f"[查看原始动态]({original_url})")
    link_line = "  |  ".join(link_parts)

    content = post["content"].strip()
    if content:
        # 预留空间给换行与原始动态链接，确保不超过 Discord 4096 字上限
        suffix = f"\n\n{link_line}"
        max_body = MAX_EMBED_DESCRIPTION - len(suffix)
        if len(content) > max_body:
            content = content[: max_body - 3].rstrip() + "..."
        description = f"{content}{suffix}"
    else:
        description = link_line

    color = ACCOUNT_COLORS.get(post["author_handle"], DEFAULT_COLOR)
    author_obj: dict[str, str] = {
        "name": post["author_display"],
        "url": original_url,
    }
    if post["author_avatar"]:
        author_obj["icon_url"] = post["author_avatar"]

    main_embed: dict[str, Any] = {
        "author": author_obj,
        "url": original_url,
        "description": description,
        "color": color,
        "footer": {
            "text": f"发布时间：{post['published_at']}" if post["published_at"] else "逃离塔科夫官方资讯",
        },
    }

    embeds: list[dict[str, Any]] = [main_embed]
    images: list[str] = post["images"]
    video_posters: list[str] = post.get("video_posters") or []

    if images:
        main_embed["image"] = {"url": images[0]}
        # Discord 支援同一 url 的多个 embed 自动合并成多图卡片（最多 4 张）
        for extra_img in images[1:4]:
            embeds.append(
                {
                    "url": original_url,
                    "image": {"url": extra_img},
                }
            )
    elif video_posters:
        # 纯视频动态在卡片中显示视频封面缩图
        main_embed["image"] = {"url": video_posters[0]}

    return {
        "embeds": embeds,
    }


def parse_webhook_urls(raw: str) -> list[str]:
    """解析 DISCORD_WEBHOOK_URL，支援以换行或逗号分隔多个频道的 Webhook 网址。"""
    urls: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[\r\n,]+", raw or ""):
        url = part.strip()
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _post_webhook(webhook_url: str, payload: dict[str, Any], label: str, max_retries: int = 3) -> None:
    """发送单一 Webhook JSON payload，内建 Rate Limit 重试机制。"""
    for attempt in range(1, max_retries + 1):
        resp = requests.post(webhook_url, json=payload, timeout=20)
        if resp.status_code in (200, 204):
            return
        if resp.status_code == 429:
            retry_after = 2.0
            try:
                retry_after = float(resp.json().get("retry_after", 2.0))
            except ValueError:
                pass
            wait_sec = retry_after + 0.5
            print(f"[WARN] Discord Rate Limit，等待 {wait_sec:.1f}s 后重试 ({attempt}/{max_retries})...")
            time.sleep(wait_sec)
            continue
        resp.raise_for_status()

    raise RuntimeError(f"发送至 Discord 失败（已达重试上限）：{label}")


def send_to_discord(webhook_url: str, post: dict[str, Any], max_retries: int = 3) -> None:
    """透过单一 Discord Webhook 发送 Embed 卡片；若含视频则附带直链让 Discord 内嵌播放。"""
    payload = build_discord_payload(post)
    _post_webhook(webhook_url, payload, post["original_url"], max_retries=max_retries)

    # Discord Embed 无法直接内嵌视频播放器，因此另外发送纯视频直链消息让 Discord 自动渲染可播放视频
    videos: list[str] = post.get("videos") or []
    if videos:
        time.sleep(0.5)
        video_payload = {"content": "\n".join(videos)}
        _post_webhook(webhook_url, video_payload, f"{post['original_url']} (video)", max_retries=max_retries)


def send_to_all_webhooks(webhook_urls: list[str], post: dict[str, Any]) -> None:
    """将动态依序发送至所有已设定的 Discord Webhook 频道。"""
    total = len(webhook_urls)
    for idx, url in enumerate(webhook_urls, start=1):
        if total > 1:
            print(f"[INFO]   -> 推播至频道 {idx}/{total}...")
        send_to_discord(url, post)
        if idx < total:
            time.sleep(0.5)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="抓取《逃离塔科夫中文Wiki》官方资讯并推播至 Discord Webhook"
    )
    parser.add_argument(
        "--state-file",
        default=DEFAULT_STATE_FILE,
        help=f"已发送记录档路径（预设：{DEFAULT_STATE_FILE}）",
    )
    parser.add_argument(
        "--send-latest",
        action="store_true",
        help="首次执行（无记录档时）测试发送最新一则动态，而非仅静默记录",
    )
    parser.add_argument(
        "--force-send-latest",
        action="store_true",
        help="强制重发最新一则动态至所有已设定频道（无视 last_seen.json，用于测试新 Webhook）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅抓取并印出解析结果，不发送 Discord 也不写入记录档",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    state_path = Path(args.state_file)

    send_latest_env = os.environ.get("SEND_LATEST_ON_INIT", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    force_send_env = os.environ.get("FORCE_SEND_LATEST", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    send_latest_on_init = args.send_latest or send_latest_env
    force_send_latest = args.force_send_latest or force_send_env
    webhook_urls = parse_webhook_urls(os.environ.get("DISCORD_WEBHOOK_URL", ""))

    excluded_raw = os.environ.get("EXCLUDED_ACCOUNTS", DEFAULT_EXCLUDED_ACCOUNTS)
    excluded_accounts = parse_excluded_accounts(excluded_raw)

    print(f"[INFO] 正在抓取：{TARGET_URL}")
    if excluded_accounts:
        print(f"[INFO] 已排除账号：{', '.join(sorted(excluded_accounts))}")
    posts = fetch_news(TARGET_URL, excluded_accounts=excluded_accounts)
    print(f"[INFO] 过滤后共解析到 {len(posts)} 则官方动态。")

    if not posts:
        print("[WARN] 未解析到任何动态，请检查目标网页结构是否有变动。")
        return 1

    if args.dry_run:
        print("[DRY-RUN] 显示最新 3 则解析结果：")
        for idx, post in enumerate(posts[:3], start=1):
            preview = post["content"].replace("\n", " ")
            if len(preview) > 80:
                preview = preview[:80] + "..."
            print(
                f"  {idx}. [{post['published_at']}] {post['author_display']} | "
                f"图:{len(post['images'])} 视频:{len(post.get('videos') or [])} | {post['original_url']}\n"
                f"     内文: {preview or '(纯媒体动态)'}"
            )
        return 0

    state = load_state(state_path)

    # 手动强制测试模式：无视 last_seen.json 直接发送最新一则至所有频道
    if force_send_latest:
        if not webhook_urls:
            print("[ERROR] 已开启强制测试发送，但未设定环境变量 DISCORD_WEBHOOK_URL。", file=sys.stderr)
            return 1
        latest_post = posts[0]
        print(
            f"[INFO] 强制测试发送最新一则至 {len(webhook_urls)} 个频道："
            f"{latest_post['author_display']} ({latest_post['original_url']})"
        )
        send_to_all_webhooks(webhook_urls, latest_post)
        if state is None:
            initial_urls = [p["original_url"] for p in reversed(posts)]
            save_state(state_path, initial_urls)
            print(f"[INFO] 同时已初始化记录档 {state_path}。")
        return 0

    # 首次执行（无记录档）
    if state is None:
        print(f"[INFO] 首次执行，未找到记录档 {state_path}。")
        if send_latest_on_init:
            if not webhook_urls:
                print("[ERROR] 已开启首次发送测试，但未设定环境变量 DISCORD_WEBHOOK_URL。", file=sys.stderr)
                return 1
            latest_post = posts[0]
            print(
                f"[INFO] 首次测试发送最新一则至 {len(webhook_urls)} 个频道："
                f"{latest_post['author_display']} ({latest_post['original_url']})"
            )
            send_to_all_webhooks(webhook_urls, latest_post)

        # 将目前页面上的动态由旧到新写入记录档，避免下一次排程时旧闻洗版
        initial_urls = [p["original_url"] for p in reversed(posts)]
        save_state(state_path, initial_urls)
        print(f"[INFO] 已初始化记录档 {state_path}（记录 {len(initial_urls)} 笔基线动态，避免洗版）。")
        return 0

    sent_urls: list[str] = state.get("sent_urls", [])
    sent_set = set(sent_urls)

    # 由上往下比对，找出尚未发送的新动态
    new_posts = [p for p in posts if p["original_url"] not in sent_set]

    if not new_posts:
        print("[INFO] 目前没有新的官方动态。")
        return 0

    if not webhook_urls:
        print("[ERROR] 发现新动态，但未设定环境变量 DISCORD_WEBHOOK_URL。", file=sys.stderr)
        return 1

    # 依时间由旧到新依序推送
    new_posts_oldest_first = list(reversed(new_posts))
    print(f"[INFO] 发现 {len(new_posts_oldest_first)} 则新动态，准备依序推送至 {len(webhook_urls)} 个频道...")

    for idx, post in enumerate(new_posts_oldest_first, start=1):
        print(f"[INFO] ({idx}/{len(new_posts_oldest_first)}) 发送：{post['author_display']} - {post['original_url']}")
        send_to_all_webhooks(webhook_urls, post)

        # 每成功发送一则即更新记录档，避免中途失败造成重复推播
        sent_urls.append(post["original_url"])
        sent_set.add(post["original_url"])
        save_state(state_path, sent_urls)

        if idx < len(new_posts_oldest_first):
            time.sleep(1.0)

    print("[INFO] 所有新动态推送完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
