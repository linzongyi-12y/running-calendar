"""多品牌跑步活动监控与通知（adidas / NIKE / ON）。

用法：
  python monitor.py list [--all] [--brand adidas|nike|on]  查看当前活动清单
  python monitor.py check                                  检查一次，有新活动或状态变化时推送
  python monitor.py watch                                  按配置间隔循环监控并推送
  python monitor.py notify-test                            发送一条 PushPlus 测试消息
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

from notify import push
from providers import Activity, PROVIDERS, fetch_all

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.toml"
STATE_PATH = ROOT / "state.json"


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_config() -> dict:
    return tomllib.loads(CONFIG_PATH.read_text("utf-8"))


def load_state() -> dict[str, dict]:
    return json.loads(STATE_PATH.read_text("utf-8")) if STATE_PATH.exists() else {}


def save_state(state: dict[str, dict]) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")


def format_line(a: Activity) -> str:
    parts = [f"[{a.brand}] [{a.status}] {a.name}"]
    if a.event_time:
        parts.append(f"活动: {a.event_time}")
    if a.reg_begin:
        parts.append(f"开放报名: {a.reg_begin}")
    if a.location:
        parts.append(f"地点: {a.location}")
    if a.extra:
        parts.append(a.extra)
    return " | ".join(parts)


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


def cmd_list(cfg: dict, args: argparse.Namespace) -> None:
    city = args.city or cfg["monitor"]["city"]
    brands = [args.brand] if args.brand else cfg["monitor"]["brands"]
    activities, errors = fetch_all(brands, city)
    for b, err in errors.items():
        log(f"[{b}] 查询失败：{err}")
    shown = activities if args.all else [a for a in activities if a.active]
    if not shown:
        print(f"城市「{city}」当前没有{'活动' if args.all else '未结束的活动'}。")
        return
    by_brand: dict[str, list[Activity]] = {}
    for a in shown:
        by_brand.setdefault(a.brand, []).append(a)
    for brand, group in by_brand.items():
        print(f"\n=== {brand}（{len(group)} 场）===")
        for a in group:
            print("  " + format_line(a))


def run_check(cfg: dict, notify_initial: bool = False) -> None:
    mon = cfg["monitor"]
    token = cfg["notify"]["pushplus_token"]
    city = mon["city"]
    activities, errors = fetch_all(mon["brands"], city)
    for b, err in errors.items():
        log(f"[{b}] 查询失败：{err}")

    active = [a for a in activities if a.active]
    prev = load_state()
    is_first = not STATE_PATH.exists()

    changes: list[tuple[str, Activity]] = []
    for a in active:
        old = prev.get(a.key)
        if old is None:
            changes.append(("新活动", a))
        elif mon.get("notify_on_status_change", True) and old.get("status") != a.status:
            changes.append((f"状态变更 {old.get('status')}→{a.status}", a))

    # 更新已见活动状态（保留历史上所有已见 key，避免活动重新出现时重复推送）
    for a in activities:
        prev[a.key] = {"brand": a.brand, "name": a.name, "status": a.status, "event_time": a.event_time}
    save_state(prev)

    if is_first:
        log(f"首次运行：已记录 {len(active)} 个未结束活动（{city}）")
        for a in active:
            print("  " + format_line(a))
        if notify_initial and active:
            push(token, f"跑步活动监控已启动（{city}，共 {len(active)} 场）", format_markdown(f"{city} 当前未结束活动", [("当前", a) for a in active]))
        return

    if not changes:
        log(f"检查完成（{city}）：{len(active)} 个未结束活动，无新增或状态变化")
        return

    title = f"发现 {len(changes)} 条跑步活动更新（{city}）"
    log(title)
    for tag, a in changes:
        print(f"  [{tag}] " + format_line(a))
    push(token, title, format_markdown(title, changes))


def cmd_check(cfg: dict, args: argparse.Namespace) -> None:
    run_check(cfg, notify_initial=args.notify_initial)


def cmd_watch(cfg: dict, args: argparse.Namespace) -> None:
    interval = max(1, int(cfg["monitor"]["interval_minutes"])) * 60
    log(f"开始定时监控（每 {interval // 60} 分钟查一次，Ctrl+C 停止）")
    while True:
        run_check(cfg, notify_initial=args.notify_initial)
        time.sleep(interval)


def cmd_notify_test(cfg: dict, _args: argparse.Namespace) -> None:
    ok = push(
        cfg["notify"]["pushplus_token"],
        "跑步活动监控测试推送",
        "### 测试成功\n\n收到这条消息说明 PushPlus 推送配置正确。",
    )
    print("发送成功" if ok else "未发送（pushplus_token 为空或发送失败）")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="立即列出各品牌当前活动")
    p_list.add_argument("--all", action="store_true", help="包含已结束的活动")
    p_list.add_argument("--brand", choices=list(PROVIDERS), help="只查指定品牌")
    p_list.add_argument("--city", help="临时覆盖城市名")

    p_check = sub.add_parser("check", help="检查一次并推送新增/变更")
    p_check.add_argument("--notify-initial", action="store_true", help="首次建立基线时也发送一次汇总推送")

    p_watch = sub.add_parser("watch", help="循环监控")
    p_watch.add_argument("--notify-initial", action="store_true", help="首次启动时也发送一次汇总推送")

    sub.add_parser("notify-test", help="发送测试推送")

    args = parser.parse_args()
    cfg = load_config()
    handlers = {
        "list": cmd_list,
        "check": cmd_check,
        "watch": cmd_watch,
        "notify-test": cmd_notify_test,
    }
    try:
        handlers[args.command](cfg, args)
    except KeyboardInterrupt:
        log("已停止")


if __name__ == "__main__":
    main()
