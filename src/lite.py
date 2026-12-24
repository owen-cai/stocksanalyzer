"""Key-free daily bars and deterministic research signals.

Adapted from WorkBuddy daily_monitor.py: public Eastmoney/Tencent feeds,
MA20/MA60 regime and Wilder ATR chandelier. No portfolio or credentials copied.
"""
import argparse
import concurrent.futures
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from src.stock_list import load_stock_list_text, parse_stock_list

ROOT = Path(__file__).resolve().parent.parent
CN = timezone(timedelta(hours=8))
LOG = logging.getLogger("lite")
HISTORY_BARS = 640


def symbol(value):
    code = value.strip().lower()
    code = re.sub(r"^(hk|sh|sz|bj)", "", code)
    if not re.fullmatch(r"\d{5}|\d{6}", code):
        raise ValueError(f"Invalid stock code: {value!r}; expected 5 HK or 6 mainland digits")
    market = "hk" if len(code) == 5 else ("sh" if code[0] in "569" else "bj" if code[0] in "48" else "sz")
    secid = ("116" if market == "hk" else "1" if market == "sh" else "0") + "." + code
    return code, market + code, secid


def stock_list_text():
    """Read only STOCK_LIST; never load API keys or optional SDKs."""
    text = load_stock_list_text(ROOT)
    return text if text is not None else ""


def configured_stocks():
    return parse_stock_list(stock_list_text())[0]


def configured_exclusions():
    """Only code tokens at the start of a comment disable symbols."""
    return parse_stock_list(stock_list_text())[1]


def stock_universe(explicit=None):
    """Use only active STOCK_LIST entries unless an explicit list is supplied."""
    disabled = configured_exclusions()
    comment_exclusions = [{"code": code, "source": "STOCK_LIST",
                           "reason": "被 # 注释，排除分析"} for code in sorted(disabled)]
    if explicit is not None:
        codes = list(dict.fromkeys(symbol(c)[0] for c in explicit.split(",") if c.strip()))
        return [c for c in codes if c not in disabled], {
            "mode": "explicit", "sources": {}, "excluded": comment_exclusions}
    codes = sorted({symbol(value)[0] for value in configured_stocks()} - disabled)
    sources = {code: ["STOCK_LIST"] for code in codes}
    return codes, {"mode": "stock_list", "sources": sources, "excluded": comment_exclusions}


def request_json(url, timeout):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    with urlopen(req, timeout=timeout) as response:
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("Response exceeds 4 MB")
    return json.loads(raw.decode("utf-8"))


def validate_bars(bars):
    normalized = {}
    today = datetime.now(CN).date()
    for bar in bars:
        day = datetime.strptime(bar["date"], "%Y-%m-%d").date()
        values = [float(bar[k]) for k in ("open", "close", "high", "low", "volume")]
        o, c, h, low, volume = values
        if day > today or not all(math.isfinite(v) for v in values):
            raise ValueError("Invalid date or nonfinite OHLCV")
        if min(o, c, low) <= 0 or volume < 0 or low > min(o, c) or h < max(o, c, low):
            raise ValueError("Invalid OHLCV bounds")
        normalized[bar["date"]] = dict(zip(("open", "close", "high", "low", "volume"), values),
                                       date=bar["date"])
    if not normalized:
        raise ValueError("Empty price history")
    return [normalized[d] for d in sorted(normalized)]


def fetch(code, cache_dir, timeout=8, offline=False):
    code, tx, secid = symbol(code)
    cache = cache_dir / (code + ".json")
    errors = []
    if not offline:
        # One attempt per independent source keeps retries bounded.
        for source in ("tencent", "eastmoney"):
            try:
                if source == "tencent":
                    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?" + urlencode(
                        {"param": f"{tx},day,,,{HISTORY_BARS},qfq"})
                    node = request_json(url, timeout)["data"][tx]
                    rows = node.get("qfqday") or node.get("day") or []
                    bars = [dict(zip(("date", "open", "close", "high", "low", "volume"), r[:6]))
                            for r in rows]
                    quote = node.get("qt", {}).get(tx, [])
                    name = str(quote[1]) if len(quote) > 1 else code
                    adjustment = "qfq" if node.get("qfqday") else "unadjusted"
                else:
                    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + urlencode({
                        "secid": secid, "fields1": "f1,f2,f3,f4,f5,f6",
                        "fields2": "f51,f52,f53,f54,f55,f56", "klt": 101, "fqt": 1,
                        "end": datetime.now(CN).strftime("%Y%m%d"), "lmt": HISTORY_BARS})
                    node = request_json(url, timeout)["data"]
                    bars = [dict(zip(("date", "open", "close", "high", "low", "volume"), r.split(",")[:6]))
                            for r in node["klines"]]
                    name, adjustment = node.get("name", code), "qfq"
                data = {"code": code, "name": name, "source": source, "adjustment": adjustment,
                        "fetched_at": datetime.now(CN).isoformat(), "bars": validate_bars(bars),
                        "requested_bars": HISTORY_BARS}
                if len(data["bars"]) < 65:
                    raise ValueError(f"Source returned only {len(data['bars'])} bars; need at least 65")
                try:
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    temp = cache.with_suffix(".tmp")
                    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                    temp.replace(cache)
                except OSError as exc:
                    LOG.warning("%s cache write failed: %s", code, exc)
                return dict(data, cached=False, source_errors=errors)
            except Exception as exc:
                errors.append(f"{source}: {type(exc).__name__}: {exc}")
                LOG.warning("%s %s failed: %s", code, source, exc)
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data["code"] != code or data.get("adjustment") not in ("qfq", "unadjusted"):
                raise ValueError("Cache identity/adjustment mismatch")
            data["bars"] = validate_bars(data["bars"])
            return dict(data, cached=True, source_errors=errors)
        except (ValueError, KeyError, OSError) as exc:
            errors.append(f"cache: {exc}")
    raise ValueError("; ".join(errors) or "No local cache; run once online")


def ema(values, period):
    result = values[0]
    out = []
    for value in values:
        result += 2 / (period + 1) * (value - result)
        out.append(result)
    return out


def analyze(data, now=None, wyckoff_settings=None):
    now = now or datetime.now(CN)
    bars = data["bars"]
    provisional = bars[-1]["date"] == now.date().isoformat() and now.hour < 16
    if provisional:
        bars = bars[:-1]
    if len(bars) < 65:
        raise ValueError(f"Need 65 completed daily bars, got {len(bars)}")
    close = [b["close"] for b in bars]
    px = close[-1]
    ma = {n: sum(close[-n:]) / n for n in (5, 10, 20, 60)}
    slope = (ma[20] / (sum(close[-26:-6]) / 20) - 1) * 100
    tr = [max(b["high"] - b["low"], abs(b["high"] - prev["close"]),
              abs(b["low"] - prev["close"])) for prev, b in zip(bars, bars[1:])]
    atr = sum(tr[:14]) / 14
    for value in tr[14:]:
        atr = (atr * 13 + value) / 14
    atr_pct = atr / px * 100
    mult = 2 if atr_pct < 2 else 2.5 if atr_pct < 3.5 else 3 if atr_pct < 5 else 2.5
    chandelier = max(b["high"] for b in bars[-20:]) - mult * atr
    dif = [a - b for a, b in zip(ema(close, 12), ema(close, 26))]
    hist = dif[-1] - ema(dif, 9)[-1]
    changes = [b - a for a, b in zip(close[-15:], close[-14:])]
    gain = sum(max(x, 0) for x in changes)
    loss = sum(max(-x, 0) for x in changes)
    rsi = 50 if gain == loss == 0 else 100 if loss == 0 else 100 - 100 / (1 + gain / loss)
    previous_volume = sum(b["volume"] for b in bars[-6:-1]) / 5
    ratio = bars[-1]["volume"] / previous_volume if previous_volume > 0 else None
    bias = (px / ma[5] - 1) * 100
    trend = 20 * (px >= ma[20]) + 15 * (ma[20] >= ma[60]) + 10 * (slope > 0)
    momentum = 15 * (hist > 0) + 10 * (40 <= rsi <= 70)
    volume = (15 if ratio is not None and ratio >= 1 and close[-1] >= close[-2]
              else 8 if ratio is not None else 0)
    risk = 15 * (atr_pct <= 4 and bias <= 5 and px > chandelier)
    scores = {"trend_45": trend, "momentum_25": momentum, "volume_15": volume, "risk_15": risk}
    regime = ("trend_up" if slope > 0 else "weak_rebound") if px >= ma[20] else (
        "pullback" if slope > 0 else "trend_down")
    warnings = []
    if data["cached"]:
        warnings.append("Cached data; live retrieval unavailable or offline requested")
    age = (now.date() - datetime.strptime(bars[-1]["date"], "%Y-%m-%d").date()).days
    if age > 5:
        warnings.append(f"Stale history: {age} calendar days")
    if provisional:
        warnings.append("Today's unfinished bar excluded")
    if data["adjustment"] != "qfq":
        warnings.append("Unadjusted prices: corporate actions may distort signals")
    if bias > 5:
        warnings.append("MA5 distance above 5%; avoid chasing")
    if px <= chandelier:
        warnings.append("Below chandelier reference")
    if px < ma[60]:
        warnings.append("Below MA60 trend reference")
    valid = not data["cached"] and age <= 5 and data["adjustment"] == "qfq"
    from src.wyckoff import analyze_wyckoff
    wyckoff = analyze_wyckoff(bars, quality_ok=valid, settings=wyckoff_settings, code=data["code"])
    return {"code": data["code"], "name": data["name"], "date": bars[-1]["date"], "close": px,
            "source": data["source"], "cached": data["cached"], "adjustment": data["adjustment"],
            "fetched_at": data["fetched_at"], "source_errors": data.get("source_errors", []),
            "status": "ok" if valid else "review_required", "regime": regime,
            "research_score": sum(scores.values()), "components": scores,
            "ma": ma, "ma20_slope_pct": slope, "atr14": atr, "atr_pct": atr_pct,
            "chandelier_reference": chandelier, "rsi14_simple": rsi,
            "macd_histogram": hist, "volume_ratio_previous5": ratio, "warnings": warnings,
            "history": {"requested": data.get("requested_bars"), "received": len(data["bars"]),
                        "completed": len(bars), "start": bars[0]["date"], "end": bars[-1]["date"],
                        "shortfall": max(0, data.get("requested_bars", len(bars)) - len(bars))},
            "wyckoff": wyckoff}


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Key-free A/HK stock research report")
    parser.add_argument("--stocks", help="Comma separated mainland/HK codes")
    parser.add_argument("--offline", action="store_true", help="Use explicitly marked JSON caches")
    parser.add_argument("--timeout", type=float, default=8)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--no-notify", action="store_true", help="Disable notification delivery")
    parser.add_argument("--notify-wechat", action="store_true",
                        help="Compatibility option; configured notifications are enabled by default")
    parser.add_argument("--dry-run", action="store_true", help="Fetch/cache bars only")
    parser.add_argument("--wyckoff-config", type=Path, default=ROOT / "wyckoff_rules.json",
                        help="Wyckoff observation thresholds")
    args = parser.parse_args(argv)
    if not 0 < args.timeout <= 30 or not 1 <= args.workers <= 4:
        parser.error("timeout must be in (0,30]; workers in [1,4]")
    from src.wyckoff import load_settings
    try:
        wyckoff_settings = load_settings(args.wyckoff_config)
    except (OSError, ValueError, TypeError) as exc:
        parser.error(f"Invalid Wyckoff configuration: {exc}")
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", force=True)
    try:
        codes, universe = stock_universe(args.stocks)
    except (OSError, ValueError) as exc:
        parser.error(f"Invalid stock universe: {exc}")
    codes = list(dict.fromkeys(c.strip() for c in codes if c.strip()))
    if not codes:
        parser.error("No stock codes supplied")
    results, failures = [], []

    def process(code):
        data = fetch(code, ROOT / "data" / "lite_cache", args.timeout, args.offline)
        return ({"code": data["code"], "source": data["source"], "cached": data["cached"],
                 "status": "fetched"} if args.dry_run else analyze(data, wyckoff_settings=wyckoff_settings))

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(process, c): c for c in codes}
        for count, future in enumerate(concurrent.futures.as_completed(futures), 1):
            code = futures[future]
            try:
                item = future.result()
                results.append(item)
                LOG.info("[%d/%d] %s %s %s", count, len(codes), code, item["status"], item["source"])
            except Exception as exc:
                failures.append({"code": code, "error": str(exc)})
                LOG.error("[%d/%d] %s failed: %s", count, len(codes), code, exc)
    results.sort(key=lambda r: r["code"])
    now = datetime.now(CN)
    payload = {"generated_at": now.isoformat(), "mode": "fetch" if args.dry_run else "local_research",
               "method": "Heuristic weights, not backtested probabilities or personalized trading advice",
               "results": results, "failures": failures, "wyckoff_rules": wyckoff_settings["rules"],
               "universe": universe, "requested_codes": codes}
    directory = ROOT / "reports"
    directory.mkdir(exist_ok=True)
    stem = directory / ("lite_" + now.strftime("%Y%m%d_%H%M%S"))
    stem.with_suffix(".json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    from src.lite_report import render_report
    report = render_report(payload)
    stem.with_suffix(".md").write_text(report, encoding="utf-8")
    chinese_path = directory / ("report_" + now.strftime("%Y%m%d_%H%M%S") + ".md")
    chinese_path.write_text(report, encoding="utf-8")
    LOG.info("中文日报: %s", chinese_path)
    LOG.info("Report: %s.md; completed=%d failed=%d", stem, len(results), len(failures))
    notification_failed = False
    if not args.no_notify and not args.dry_run:
        from src.lite_notify import send_wechat
        payload["notification"] = send_wechat(payload, report, ROOT)
        stem.with_suffix(".json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        notification_failed = payload["notification"]["status"] not in ("sent", "accepted", "disabled")
        LOG.log(logging.ERROR if notification_failed else logging.INFO,
                "%s", payload["notification"]["message"])
    if notification_failed:
        return 1
    return 1 if failures else 2 if any(r.get("status") == "review_required" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
