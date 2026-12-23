"""本机静默同步脚本：拉取远端 → 导出全品牌活动（含国内 IP 的 adidas）→ 有变化则提交推送。

供 Windows 计划任务通过 pythonw.exe 静默调用，日志写入同目录 sync.log。
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "sync.log"
MAX_LOG_BYTES = 200_000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(msg: str) -> None:
    if LOG_PATH.exists() and LOG_PATH.stat().st_size > MAX_LOG_BYTES:
        LOG_PATH.write_text("", encoding="utf-8")
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")


def run(cmd: list[str], timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        creationflags=NO_WINDOW,
    )


def main() -> int:
    # 1. 先同步远端 GitHub Actions 的提交，避免冲突
    pull = run(["git", "pull", "--rebase", "--autostash"])
    if pull.returncode != 0:
        log(f"git pull 失败：{pull.stderr.strip() or pull.stdout.strip()}")
        return 1

    # 2. 用本机国内 IP 抓取 adidas / NIKE / ON 并写入 docs/data.json
    py = str(Path(sys.executable).with_name("python.exe"))
    exp = run([py, str(ROOT / "export_web.py"), "--notify"])
    out = (exp.stdout or "").strip()
    if exp.returncode != 0:
        log(f"export_web 失败：{exp.stderr.strip() or out}")
        return 1
    log(out.replace("\n", " | "))

    # 3. 只有 docs/data.json 或 docs/state.json 发生变化才提交推送
    diff = run(["git", "diff", "--quiet", "docs/data.json", "docs/state.json"])
    if diff.returncode == 0:
        log("数据无变化，跳过推送")
        return 0

    run(["git", "add", "docs/data.json", "docs/state.json"])
    commit = run(["git", "commit", "-m", "chore: local sync activities"])
    if commit.returncode != 0:
        log(f"git commit 失败：{commit.stderr.strip() or commit.stdout.strip()}")
        return 1

    push = run(["git", "push"])
    if push.returncode != 0:
        # 偶发与 GitHub Actions 同时提交：拉一次再推
        run(["git", "pull", "--rebase"])
        push = run(["git", "push"])
        if push.returncode != 0:
            log(f"git push 失败：{push.stderr.strip() or push.stdout.strip()}")
            return 1
    log("已推送到 GitHub")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        log(f"未捕获异常：{exc}")
        raise SystemExit(1)
