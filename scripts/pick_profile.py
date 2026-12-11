#!/usr/bin/env python3
"""Sticky profile selector for gflow-cli.

Stays on the current default profile as long as it is authenticated and has at
least ``--switch-below`` credits (default: 100). Only checks all profiles and
switches (via ``gflow auth use``) when the sticky profile drops below the
threshold or fails authentication.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any


DEFAULT_TTL_SECONDS = 900  # 15 minutes
DEFAULT_SWITCH_THRESHOLD = 100
NON_FALLBACK_EXIT_CODES = {4, 6, 11}  # 4/6: Flow rate-limit/503; 11: profile busy/config


class GflowCommandError(RuntimeError):
    """Structured error carrying gflow CLI exit code and stderr/stdout detail."""

    def __init__(self, args: list[str], returncode: int, detail: str) -> None:
        self.args_list = args
        self.returncode = returncode
        self.detail = detail
        super().__init__(f"gflow {' '.join(args)} failed (exit {returncode}): {detail}")


def resolve_gflow_home() -> Path:
    """Return gflow-cli home directory matching platformdirs Windows convention."""
    env_home = os.environ.get("GFLOW_CLI_HOME", "").strip()
    if env_home:
        return Path(env_home)
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "ffroliva" / "gflow-cli"
    return Path.home() / "AppData" / "Local" / "ffroliva" / "gflow-cli"


def load_dotenv(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from a .env file without modifying env."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def build_child_env(home_dir: Path) -> dict[str, str]:
    """Ensure proxy vars match GFLOW_CLI_BROWSER_PROXY and sanitize NO_PROXY for httpx."""
    env = os.environ.copy()
    dotenv_vals = load_dotenv(home_dir / ".env")
    browser_proxy = (
        env.get("GFLOW_CLI_BROWSER_PROXY")
        or dotenv_vals.get("GFLOW_CLI_BROWSER_PROXY")
        or ""
    ).strip()
    if browser_proxy:
        env.setdefault("HTTP_PROXY", browser_proxy)
        env.setdefault("HTTPS_PROXY", browser_proxy)
    no_proxy = env.get("NO_PROXY", "")
    if no_proxy:
        cleaned = [item.strip() for item in no_proxy.split(",") if item.strip() not in ("", "::1", "[::1]")]
        env["NO_PROXY"] = ",".join(cleaned) if cleaned else "localhost,127.0.0.1"
    return env


def read_default_profile(home_dir: Path) -> str | None:
    """Read default_profile from $GFLOW_CLI_HOME/config.toml if present."""
    cfg_path = home_dir / "config.toml"
    if not cfg_path.is_file():
        return None
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    val = data.get("default_profile")
    return val.strip() if isinstance(val, str) and val.strip() else None


def run_gflow_json(home_dir: Path, args: list[str], *, timeout: int = 180) -> dict[str, Any]:
    """Run a gflow CLI command and parse JSON stdout."""
    env = build_child_env(home_dir)
    proc = subprocess.run(
        ["gflow", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise GflowCommandError(args, proc.returncode, detail)
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError(f"Invalid JSON from gflow {' '.join(args)}: {proc.stdout[:300]}") from exc


def renew_profile_session(home_dir: Path, profile_name: str) -> bool:
    """Try headless cookie refresh via ``gflow auth renew`` once without re-login."""
    env = build_child_env(home_dir)
    proc = subprocess.run(
        ["gflow", "auth", "renew", "--profile", profile_name, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=90,
        check=False,
    )
    return proc.returncode == 0


def set_default_profile(home_dir: Path, profile_name: str) -> None:
    """Persist new sticky default profile via ``gflow auth use``."""
    env = build_child_env(home_dir)
    proc = subprocess.run(
        ["gflow", "auth", "use", profile_name],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"gflow auth use {profile_name} failed: {detail}")


def read_cache(cache_path: Path, ttl_seconds: int) -> dict[str, Any] | None:
    """Return cached credits payload if present and within TTL."""
    if not cache_path.is_file():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    fetched_at = payload.get("fetched_at")
    if not isinstance(fetched_at, (int, float)) or time.time() - fetched_at > ttl_seconds:
        return None
    if not isinstance(payload.get("profiles"), list) or not payload["profiles"]:
        return None
    return payload


def save_cache(cache_path: Path, payload: dict[str, Any]) -> None:
    """Write normalized cache JSON."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch_single_profile(home_dir: Path, profile_name: str) -> dict[str, Any]:
    """Query one profile via ``gflow credits user`` without touching others."""
    data = run_gflow_json(home_dir, ["credits", "user", "--profile", profile_name, "--json"], timeout=90)
    return data


def fetch_all_profiles(home_dir: Path) -> dict[str, Any]:
    """Query all saved profiles via ``gflow credits list``."""
    data = run_gflow_json(home_dir, ["credits", "list", "--json"], timeout=180)
    return {
        "fetched_at": time.time(),
        "status": data.get("status"),
        "total_credits": data.get("total_credits", 0),
        "profiles": data.get("profiles", []),
    }


def select_sticky_profile(
    profiles: list[dict[str, Any]],
    *,
    sticky_name: str | None,
    switch_below: int = DEFAULT_SWITCH_THRESHOLD,
    allow_zero: bool = False,
) -> tuple[dict[str, Any], bool, str | None]:
    """Keep sticky profile while >= switch_below; otherwise switch to highest credits."""
    valid = [
        item
        for item in profiles
        if item.get("authenticated") is True and isinstance(item.get("credits"), int)
    ]
    if not valid:
        raise LookupError("没有可用的已登录 gflow 账号，请先尝试 `gflow auth renew --all`，仍失败再执行 `gflow auth login --profile <别名> --browser chrome`。")

    resolved_sticky = sticky_name or next(
        (str(item["profile"]) for item in profiles if item.get("is_default")),
        None,
    )
    sticky_item = next((item for item in valid if item.get("profile") == resolved_sticky), None)

    if sticky_item is not None:
        if allow_zero or int(sticky_item["credits"]) >= switch_below:
            return sticky_item, False, resolved_sticky

    eligible = valid if allow_zero else [item for item in valid if int(item["credits"]) > 0]
    if not eligible:
        raise LookupError("所有已登录 gflow 账号当前积分均为 0；若当前所选模型不扣积分，可传 --allow-zero。")

    best = max(
        eligible,
        key=lambda item: (
            int(item["credits"]),
            1 if item.get("profile") == resolved_sticky else 0,
            str(item.get("profile", "")),
        ),
    )
    # If all accounts are below threshold and sticky still has >= others, avoid lateral switching.
    if sticky_item is not None and int(sticky_item["credits"]) > 0 and int(sticky_item["credits"]) >= int(best["credits"]):
        return sticky_item, False, resolved_sticky

    switched = resolved_sticky is not None and best.get("profile") != resolved_sticky
    return best, switched, resolved_sticky


def apply_spend(cache_path: Path, profile_name: str, spent: int) -> dict[str, Any]:
    """Locally decrement cached credits for a profile after a generation."""
    if not cache_path.is_file():
        return {"ok": True, "updated": False}
    payload = json.loads(cache_path.read_text(encoding="utf-8-sig"))
    updated = False
    for item in payload.get("profiles", []):
        if item.get("profile") == profile_name and isinstance(item.get("credits"), int):
            item["credits"] = max(0, int(item["credits"]) - max(0, spent))
            updated = True
    if updated:
        payload["total_credits"] = sum(
            int(item["credits"])
            for item in payload.get("profiles", [])
            if item.get("authenticated") is True and isinstance(item.get("credits"), int)
        )
        save_cache(cache_path, payload)
    return {"ok": True, "updated": updated}


def main() -> int:
    parser = argparse.ArgumentParser(description="Sticky profile selector for gflow-cli.")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON.")
    parser.add_argument("--refresh", action="store_true", help="Refresh active sticky profile from Flow.")
    parser.add_argument("--refresh-all", action="store_true", help="Refresh all profiles from Flow.")
    parser.add_argument("--invalidate", action="store_true", help="Delete cached credits and exit.")
    parser.add_argument("--allow-zero", action="store_true", help="Allow selecting 0-credit authenticated profiles.")
    parser.add_argument("--switch-below", type=int, default=DEFAULT_SWITCH_THRESHOLD, help="Switch only when sticky credits < N (default: 100).")
    parser.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS, help="Cache TTL in seconds.")
    parser.add_argument("--no-sync-default", action="store_true", help="Do not call `gflow auth use` on switch.")
    parser.add_argument("--spend", nargs=2, metavar=("PROFILE", "CREDITS"), help="Deduct spent credits from cache.")
    args = parser.parse_args()

    home_dir = resolve_gflow_home()
    cache_path = home_dir / "credits-cache.json"

    if args.invalidate:
        if cache_path.exists():
            cache_path.unlink()
        print(json.dumps({"ok": True, "invalidated": True}, ensure_ascii=False) if args.json else "cache invalidated")
        return 0

    if args.spend:
        prof, amount = args.spend[0], int(args.spend[1])
        res = apply_spend(cache_path, prof, amount)
        print(json.dumps(res, ensure_ascii=False) if args.json else f"updated={res['updated']}")
        return 0

    sticky_name = read_default_profile(home_dir)
    source = "cache"
    payload = None if (args.refresh or args.refresh_all) else read_cache(cache_path, args.ttl_seconds)

    if payload is None:
        source = "live"
        if not args.refresh_all and sticky_name:
            try:
                single = fetch_single_profile(home_dir, sticky_name)
                if single.get("authenticated") is not True:
                    if renew_profile_session(home_dir, sticky_name):
                        single = fetch_single_profile(home_dir, sticky_name)
                if single.get("authenticated") is True and isinstance(single.get("credits"), int):
                    if args.allow_zero or int(single["credits"]) >= args.switch_below:
                        existing = read_cache(cache_path, 10**9) or {"profiles": []}
                        others = [p for p in existing.get("profiles", []) if p.get("profile") != sticky_name]
                        merged = [single, *others]
                        payload = {
                            "fetched_at": time.time(),
                            "status": "ok",
                            "total_credits": sum(int(p["credits"]) for p in merged if p.get("authenticated") is True and isinstance(p.get("credits"), int)),
                            "profiles": merged,
                        }
                        save_cache(cache_path, payload)
            except GflowCommandError as exc:
                if exc.returncode in NON_FALLBACK_EXIT_CODES:
                    msg = f"账号 {sticky_name} 查询被限流或占用 (exit {exc.returncode})，已停止扫描其他账号以防风控：{exc.detail}"
                    print(json.dumps({"ok": False, "error": msg, "exit_code": exc.returncode}, ensure_ascii=False) if args.json else f"ERROR: {msg}", file=sys.stderr)
                    return 1
                if exc.returncode == 3 and renew_profile_session(home_dir, sticky_name):
                    try:
                        single = fetch_single_profile(home_dir, sticky_name)
                        if single.get("authenticated") is True and isinstance(single.get("credits"), int):
                            if args.allow_zero or int(single["credits"]) >= args.switch_below:
                                existing = read_cache(cache_path, 10**9) or {"profiles": []}
                                others = [p for p in existing.get("profiles", []) if p.get("profile") != sticky_name]
                                merged = [single, *others]
                                payload = {
                                    "fetched_at": time.time(),
                                    "status": "ok",
                                    "total_credits": sum(int(p["credits"]) for p in merged if p.get("authenticated") is True and isinstance(p.get("credits"), int)),
                                    "profiles": merged,
                                }
                                save_cache(cache_path, payload)
                    except Exception:
                        payload = None
                else:
                    payload = None  # fall back to scanning all profiles
            except Exception:
                payload = None  # fall back to scanning all profiles

        if payload is None:
            try:
                payload = fetch_all_profiles(home_dir)
            except Exception as exc:
                print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False) if args.json else f"ERROR: {exc}", file=sys.stderr)
                return 1
            save_cache(cache_path, payload)

    try:
        chosen, switched, prev = select_sticky_profile(
            payload.get("profiles", []),
            sticky_name=sticky_name,
            switch_below=args.switch_below,
            allow_zero=args.allow_zero,
        )
    except LookupError as exc:
        print(json.dumps({"ok": False, "error": str(exc), "profiles": payload.get("profiles", [])}, ensure_ascii=False) if args.json else f"ERROR: {exc}", file=sys.stderr)
        return 2

    if switched and not args.no_sync_default:
        set_default_profile(home_dir, str(chosen["profile"]))
        for item in payload.get("profiles", []):
            item["is_default"] = item.get("profile") == chosen["profile"]
        save_cache(cache_path, payload)

    result = {
        "ok": True,
        "source": source,
        "profile": chosen["profile"],
        "credits": chosen["credits"],
        "email": chosen.get("email"),
        "switched": switched,
        "previous_profile": prev if switched else None,
        "switch_below": args.switch_below,
        "profiles": payload.get("profiles", []),
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        tag = f", switched from {prev}" if switched else ", sticky"
        print(f"{chosen['profile']} (credits={chosen['credits']}, source={source}{tag})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
