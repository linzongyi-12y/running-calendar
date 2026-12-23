"""PushPlus 微信推送（Markdown 格式）。token 为空时只在终端输出。"""
from __future__ import annotations

import json
import urllib.request

PUSHPLUS_URL = "https://www.pushplus.plus/send"


def push(token: str, title: str, content: str) -> bool:
    print(f"[通知] {title}", flush=True)
    if not token:
        return False
    body = json.dumps(
        {"token": token, "title": title, "content": content or title, "template": "markdown"}
    ).encode("utf-8")
    req = urllib.request.Request(PUSHPLUS_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
    except Exception as exc:
        print(f"[通知] PushPlus 发送失败：{exc}", flush=True)
        return False
    if data.get("code") != 200:
        print(f"[通知] PushPlus 返回错误：{data.get('msg')}", flush=True)
        return False
    return True
