"""抓取各品牌活动并导出为静态前端使用的 docs/data.json（支持在 GitHub Actions 中定时运行并可选推送）。"""
from __future__ import annotations

import argparse
import json
import os
import tomllib
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from notify import push
from providers import Activity, fetch_all

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.toml"
DOCS_DIR = ROOT / "docs"
DATA_PATH = DOCS_DIR / "data.json"
STATE_PATH = DOCS_DIR / "state.json"
TZ_CN = timezone(timedelta(hours=8))


def load_config() -> dict:
    return tomllib.loads(CONFIG_PATH.read_text("utf-8"))


def format_markdown(title: str, items: list[tuple[str, Activity]]) -> str:
    lines = [f"### {title}", ""]
    for tag, a in items:
        lines.append(f"- **{tag}** `[{a.brand}]` **{a.name}**（{a.status}）")
        details = []
        if a.reg_begin:
            details.append(f"开放报名：{a.reg_begin}")
        if a.event_time:
            details.append(f"活动时间：{a.event_time}")
        if a.location:
            details.append(f"地点：{a.location}")
        if details:
            lines.append("  " + " / ".join(details))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--city", help="临时覆盖 config.toml 中的城市")
    parser.add_argument("--notify", action="store_true", help="有新增或状态变更时通过 PushPlus 推送")
    args = parser.parse_args()

    cfg = load_config()
    mon = cfg["monitor"]
    city = args.city or mon["city"]
    brands = mon["brands"]

    activities, errors = fetch_all(brands, city)
    now_str = datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")

    # 某品牌本次抓取失败时（如 GitHub Actions 海外 IP 遇 403），保留其上次数据避免页面清空
    merged = [asdict(a) for a in activities]
    if errors and DATA_PATH.exists():
        failed_lower = {k.lower() for k in errors}
        old_items = json.loads(DATA_PATH.read_text("utf-8")).get("activities") or []
        merged.extend(x for x in old_items if str(x.get("brand", "")).lower() in failed_lower)

    DOCS_DIR.mkdir(exist_ok=True)
    payload = {
        "updated_at": now_str,
        "timezone": "Asia/Shanghai",
        "city": city,
        "brands": brands,
        "errors": errors,
        "activities": merged,
    }
    DATA_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    active_count = sum(1 for a in activities if a.active)
    print(f"[{now_str}] 已导出 {len(activities)} 场活动（未结束 {active_count} 场）到 {DATA_PATH}", flush=True)
    if errors:
        print(f"部分品牌抓取失败：{errors}", flush=True)

    if not args.notify:
        return

    token = os.environ.get("PUSHPLUS_TOKEN") or cfg["notify"].get("pushplus_token", "")
    prev = json.loads(STATE_PATH.read_text("utf-8")) if STATE_PATH.exists() else {}
    is_first = not STATE_PATH.exists()

    active = [a for a in activities if a.active]
    changes: list[tuple[str, Activity]] = []
    for a in active:
        old = prev.get(a.key)
        if old is None:
            changes.append(("新活动", a))
        elif mon.get("notify_on_status_change", True) and old.get("status") != a.status:
            changes.append((f"状态变更 {old.get('status')}→{a.status}", a))

    for a in activities:
        prev[a.key] = {"brand": a.brand, "name": a.name, "status": a.status, "event_time": a.event_time}
    STATE_PATH.write_text(json.dumps(prev, ensure_ascii=False, indent=2), encoding="utf-8")

    if is_first:
        print(f"首次建立基线（{len(active)} 场未结束），跳过首次全量推送", flush=True)
        return
    if changes:
        title = f"发现 {len(changes)} 条跑步活动更新（{city}）"
        push(token, title, format_markdown(title, changes))
    else:
        print("无新增活动或状态变更", flush=True)


if __name__ == "__main__":
    main()
