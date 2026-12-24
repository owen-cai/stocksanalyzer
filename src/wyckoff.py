"""Observable Wyckoff-inspired price/volume conditions, not phase certainty."""
import json
from pathlib import Path

DEFAULTS = {
    "box_window": 40,
    "max_box_width": 0.30,
    "max_box_drift": 0.10,
    "edge_tolerance": 0.02,
    "breakout_margin": 0.01,
    "breakout_volume": 1.5,
    "breakout_return": 0.02,
    "breakdown_volume": 1.5,
    "retest_window": 10,
    "retest_volume_fraction": 0.70,
    "heavy_volume": 1.8,
    "long_upper_wick": 0.40,
}


def load_settings(path):
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rules = dict(DEFAULTS, **payload.get("rules", {}))
    unknown = set(rules) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"Unknown Wyckoff rules: {sorted(unknown)}")
    for key, value in rules.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < float("inf"):
            raise ValueError(f"Invalid Wyckoff setting: {key}")
    for key in ("box_window", "retest_window"):
        if not isinstance(rules[key], int):
            raise ValueError(f"{key} must be an integer")
    if not 30 <= rules["box_window"] <= 120 or not 1 <= rules["retest_window"] <= 20:
        raise ValueError("box_window must be 30..120; retest_window must be 1..20")
    for key in ("max_box_width", "max_box_drift", "edge_tolerance", "breakout_margin",
                "breakout_return", "retest_volume_fraction", "long_upper_wick"):
        if rules[key] >= 1:
            raise ValueError(f"{key} must be below 1")
    for key in ("breakout_volume", "breakdown_volume", "heavy_volume"):
        if rules[key] <= 1:
            raise ValueError(f"{key} must exceed 1")
    profiles = payload.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ValueError("profiles must be an object")
    for code, profile in profiles.items():
        if not isinstance(profile, dict) or profile.get("mode") != "reference_only":
            raise ValueError(f"{code}: profiles must use reference_only mode")
        levels = [profile.get(key) for key in ("support", "resistance_low", "resistance_high", "breakout")]
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                   and 0 < v < float("inf") for v in levels) or levels != sorted(set(levels)):
            raise ValueError(f"{code}: reference prices must be positive and strictly increasing")
    return {"rules": rules, "profiles": profiles}


def mean(values):
    return sum(values) / len(values)


def box_before(bars, end, rules):
    """Exclusive end: event bars never alter the box being tested."""
    window = rules["box_window"]
    sample = bars[max(0, end - window):end]
    if len(sample) < window:
        return None
    low = min(b["low"] for b in sample)
    high = max(b["high"] for b in sample)
    width = (high - low) / low
    drift = abs(mean([b["close"] for b in sample[-5:]]) /
                mean([b["close"] for b in sample[:5]]) - 1)
    tol = rules["edge_tolerance"]
    lower_tests = sum(b["low"] <= low * (1 + tol) for b in sample)
    upper_tests = sum(b["high"] >= high * (1 - tol) for b in sample)
    qualified = (0 < width <= rules["max_box_width"] and drift <= rules["max_box_drift"]
                 and lower_tests >= 2 and upper_tests >= 2)
    return {"low": low, "high": high, "sessions": len(sample), "start_date": sample[0]["date"],
            "end_date": sample[-1]["date"], "width_pct": width * 100, "drift_pct": drift * 100,
            "lower_tests": lower_tests, "upper_tests": upper_tests, "qualified": qualified}


def event_metrics(bars, index):
    prior = bars[max(0, index - 20):index]
    today = bars[index]
    baseline = mean([b["volume"] for b in prior])
    volume_ratio = today["volume"] / baseline if baseline > 0 else None
    spread = today["high"] - today["low"]
    avg_spread = mean([b["high"] - b["low"] for b in prior])
    return {
        "volume_ratio": volume_ratio,
        "return_pct": (today["close"] / bars[index - 1]["close"] - 1) * 100,
        "spread_ratio": spread / avg_spread if avg_spread > 0 else None,
        "upper_wick_fraction": (today["high"] - max(today["open"], today["close"])) / spread if spread else 0,
        "close_location": (today["close"] - today["low"]) / spread if spread else 0.5,
    }


def box_diagnostics(bars, rules, box=None):
    """Explain each threshold; longer windows are context, not trading triggers."""
    checks = []
    if box:
        checks = [
            {"name": "箱体宽度", "actual": box["width_pct"],
             "limit": rules["max_box_width"] * 100,
             "passed": 0 < box["width_pct"] <= rules["max_box_width"] * 100, "unit": "%", "operator": "0 < 值 ≤"},
            {"name": "首尾五日均价漂移绝对值", "actual": box["drift_pct"],
             "limit": rules["max_box_drift"] * 100,
             "passed": box["drift_pct"] <= rules["max_box_drift"] * 100, "unit": "%", "operator": "≤"},
            {"name": "下沿测试次数", "actual": box["lower_tests"], "limit": 2,
             "passed": box["lower_tests"] >= 2, "unit": "次", "operator": "≥"},
            {"name": "上沿测试次数", "actual": box["upper_tests"], "limit": 2,
             "passed": box["upper_tests"] >= 2, "unit": "次", "operator": "≥"},
        ]
    windows = []
    for window in sorted({rules["box_window"], 60, 120}):
        observed = box_before(bars, len(bars) - 1, dict(rules, box_window=window))
        windows.append({"window": window, "required": window + 1,
                        "available": len(bars), "box": observed})
    return {"required": rules["box_window"] + 1, "available": len(bars),
            "missing": max(0, rules["box_window"] + 1 - len(bars)),
            "checks": checks, "windows": windows,
            "failed": [c["name"] for c in checks if not c["passed"]]}


def analyze_wyckoff(bars, quality_ok=True, settings=None, code=""):
    settings = settings or {"rules": DEFAULTS, "profiles": {}}
    rules = settings["rules"]
    if len(bars) < rules["box_window"] + 1:
        return {"state": "样本不足", "block_positive": True, "right_side_confirmed": False,
                "signals": [], "notes": ["完整日线不足以构建箱体。"], "profile": None,
                "diagnostics": box_diagnostics(bars, rules)}
    last = bars[-1]
    metrics = event_metrics(bars, len(bars) - 1)
    vr = metrics["volume_ratio"]
    volume_ok = vr is not None
    heavy = volume_ok and vr >= rules["heavy_volume"]
    stalled = abs(metrics["return_pct"]) <= 1 or (
        metrics["spread_ratio"] is not None and metrics["spread_ratio"] <= 0.8)
    effort_failure = heavy and (stalled or metrics["upper_wick_fraction"] >= rules["long_upper_wick"])
    demand = (volume_ok and vr >= rules["breakout_volume"] and metrics["return_pct"] >= 2
              and metrics["close_location"] >= 0.65 and not effort_failure)
    supply = (volume_ok and vr >= rules["breakdown_volume"] and metrics["return_pct"] <= -2
              and metrics["close_location"] <= 0.35)
    current_box = box_before(bars, len(bars) - 1, rules)
    breakout = None
    # Most recent qualified breakout only; all baselines predate that event.
    for index in range(len(bars) - 1, max(rules["box_window"] - 1,
                                        len(bars) - rules["retest_window"] - 2), -1):
        prior_box = box_before(bars, index, rules)
        if not prior_box or not prior_box["qualified"]:
            continue
        event = bars[index]
        observed = event_metrics(bars, index)
        if (observed["volume_ratio"] is not None
                and observed["volume_ratio"] >= rules["breakout_volume"]
                and observed["return_pct"] >= rules["breakout_return"] * 100
                and observed["close_location"] >= 0.65
                and event["close"] > prior_box["high"] * (1 + rules["breakout_margin"])
                and bars[index - 1]["close"] <= prior_box["high"]):
            breakout = (index, prior_box, observed)
            break
    box = breakout[1] if breakout else current_box
    qualified = bool(box and box["qualified"])
    tol = rules["edge_tolerance"]
    confirmed = False
    failed = False
    breakout_date = None
    retest_date = None
    if breakout:
        index, box, observed = breakout
        breakout_date = bars[index]["date"]
        subsequent = bars[index + 1:]
        failed = any(b["close"] < box["high"] * (1 - tol) for b in subsequent)
        # The test bar must be later than the breakout, with lower volume,
        # a close above the old ceiling and no intervening loss of that level.
        for offset, bar in enumerate(subsequent, index + 1):
            previous = bars[index + 1:offset]
            if (not any(b["close"] < box["high"] * (1 - tol) for b in previous)
                    and box["high"] * (1 - tol) <= bar["low"] <= box["high"] * (1 + tol)
                    and bar["close"] >= box["high"] and bar["close"] >= bar["open"]
                    and 0 < bar["volume"] <= bars[index]["volume"] * rules["retest_volume_fraction"]
                    and vr is not None
                    and event_metrics(bars, offset)["volume_ratio"] is not None
                    and event_metrics(bars, offset)["volume_ratio"] <= 1):
                retest_date = bar["date"]
        confirmed = bool(retest_date and not failed and last["close"] >= box["high"])
    spring = bool(qualified and last["low"] < box["low"] * (1 - rules["breakout_margin"])
                  and last["close"] >= box["low"] and metrics["close_location"] >= 0.65
                  and volume_ok and vr <= 1.2)
    breakdown = bool(qualified and volume_ok and vr >= rules["breakdown_volume"]
                     and last["close"] < box["low"] * (1 - rules["breakout_margin"]))
    near_ceiling = bool(qualified and last["high"] >= box["high"] * (1 - tol))
    upper_stall = bool(near_ceiling and not (last["close"] > box["high"] * (1 + rules["breakout_margin"]))
                       and (effort_failure or metrics["upper_wick_fraction"] >= rules["long_upper_wick"]
                            or (volume_ok and vr <= 0.8 and abs(metrics["return_pct"]) <= 1)))
    upthrust = bool(qualified and last["high"] > box["high"] * (1 + rules["breakout_margin"])
                   and last["close"] < box["high"])
    signals = []
    for flag, text in (
        (demand, "需求增强候选：放量上涨且收盘靠近日内高位"),
        (supply, "供应增强候选：放量下跌且收盘靠近日内低位"),
        (effort_failure, "努力与结果背离：放量滞涨、窄幅或长上影"),
        (upper_stall, "箱体上沿滞涨候选：留意反弹减仓观察条件"),
        (upthrust, "上冲回落（UT）候选：越过箱顶后收回箱内"),
        (spring, "Spring 候选：跌破箱底后收回，仍需后续测试"),
        (breakdown, "放量有效跌破箱底候选：原支撑假设需重新评估"),
        (bool(breakout), "JOC 候选：放量越过突破前固定箱顶"),
        (confirmed, "LPS 候选：突破之后出现缩量回踩，当前未失守箱顶"),
        (failed, "突破失效：后续收盘跌回原箱顶容忍区下方"),
    ):
        if flag:
            signals.append(text)
    previous_five = bars[-6:-1]
    dry_pullback = (last["close"] < bars[-2]["close"] and volume_ok and 0 < vr <= 0.7
                    and all(b["close"] >= box["low"] for b in previous_five)) if qualified else False
    if dry_pullback:
        signals.append("缩量回调：供应减弱候选，不能单独证明吸筹")
    blocked = (not quality_ok or not volume_ok or breakdown or supply or effort_failure
               or upper_stall or upthrust or failed)
    if breakdown:
        state = "箱底放量破位候选"
    elif failed:
        state = "突破失效"
    elif upper_stall or upthrust:
        state = "箱顶供应压力候选"
    elif confirmed:
        state = "JOC＋LPS 右侧确认候选"
    elif breakout:
        state = "JOC 突破候选，等待 LPS"
    elif spring:
        state = "Spring 候选，等待后续测试"
    elif qualified:
        state = "横向箱体候选（B–C 待验证）"
    else:
        state = "未识别合格横向箱体"
    return {
        "state": state, "box": box, "metrics": metrics, "signals": signals,
        "diagnostics": box_diagnostics(bars, rules, box),
        "supply_demand": "供应增强候选" if supply else "需求增强候选" if demand else "供需方向未确认",
        "effort_result": "量价背离，优先复核供应压力" if effort_failure else "本日未触发预设背离条件",
        "cause": (f"观察窗 {box['sessions']} 个交易日；仅为盘整代理，不能推算涨幅或确认吸筹"
                  if qualified else "未满足盘整宽度、漂移及上下沿测试条件，反弹不等于筑底完成"),
        "breakout_date": breakout_date, "retest_date": retest_date,
        "right_side_confirmed": bool(confirmed and not blocked),
        "block_positive": bool(blocked),
        "quality_ok": quality_ok,
        "notes": ["仅依据完整日线 OHLCV；未测量历史套牢盘或主力真实仓位。",
                  "B–C、Spring、UT、JOC、LPS 均为形态候选，不能据此保证熊市结束或主升浪开启。",
                  "不使用盘整时长推算目标价；固定窗口长度不代表已验证的吸筹持续时间。"],
        "profile": settings.get("profiles", {}).get(code),
    }
