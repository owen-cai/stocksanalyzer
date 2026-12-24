"""Chinese dashboard presentation for the key-free research results."""
import re


def safe(value):
    return re.sub(r"[\r\n|]", " ", str(value)).replace("<", "&lt;").replace(">", "&gt;")


def warning_text(value):
    translations = {
        "Cached data; live retrieval unavailable or offline requested": "使用本地缓存，未验证本次实时更新。",
        "Today's unfinished bar excluded": "已剔除今日尚未收盘的日线，指标基于完整交易日。",
        "Unadjusted prices: corporate actions may distort signals": "数据未复权，分红送转可能影响指标，需人工复核。",
        "MA5 distance above 5%; avoid chasing": "相对 MA5 乖离超过 5%，注意追高风险。",
        "Below chandelier reference": "收盘价低于 ATR 吊灯参考线，波动风险需关注。",
        "Below MA60 trend reference": "收盘价低于 MA60，中期趋势偏弱。",
    }
    match = re.fullmatch(r"Stale history: (\d+) calendar days", value)
    if match:
        return f"行情距生成日已有 {match[1]} 个自然日，数据可能过期。"
    return translations.get(value, safe(value))


def label(result):
    if result["status"] != "ok":
        return "⚠️", "待复核"
    ma60 = result["ma"].get(60, result["ma"].get("60"))
    if result["close"] < ma60 or result["close"] <= result["chandelier_reference"]:
        return "🔴", "关注风险"
    if result.get("wyckoff", {}).get("block_positive"):
        return "🟡", "观望"
    if result["research_score"] >= 70 and result["regime"] == "trend_up":
        return "🟢", "趋势观察"
    return "🟡", "观望"


def wyckoff_section(result):
    wy = result.get("wyckoff")
    if not wy:
        return []
    lines = ["", "### 🧱 威科夫三大定律与形态判断", "",
             f"**当前状态**：{safe(wy['state'])}", ""]
    if not wy.get("quality_ok", False):
        lines += ["> 数据质量尚待复核，所有形态仅供观察，右侧确认不生效。", ""]
    lines += ["| 定律 | 本轮观察 |", "|------|------|",
              f"| 供需定律 | {safe(wy.get('supply_demand', '数据不足'))} |",
              f"| 因果定律 | {safe(wy.get('cause', '数据不足'))} |",
              f"| 努力与结果 | {safe(wy.get('effort_result', '数据不足'))} |", ""]
    box = wy.get("box")
    if box:
        lines += [f"- 突破前观察区间：**{box['low']:.3f}–{box['high']:.3f}**；"
                  f"宽度 {box['width_pct']:.2f}%；"
                  f"{box['start_date']} 至 {box['end_date']}，{box['sessions']} 个交易日。",
                  f"- 箱体筛选：{'满足候选条件' if box['qualified'] else '未满足候选条件'}；"
                  f"下沿测试 {box['lower_tests']} 次，上沿测试 {box['upper_tests']} 次。"]
    history = result.get("history")
    if history:
        requested = history["requested"] if history["requested"] is not None else "旧缓存未记录"
        lines += ["", f"- 历史数据：请求 {requested} 根日线，返回 {history['received']} 根，"
                  f"完整日线 {history['completed']} 根；覆盖 {history['start']} 至 {history['end']}。",
                  "- 数据字段：每日开、高、低、收、成交量；直接抓取公开行情，无需额外 API KEY。"]
        if history["shortfall"]:
            lines += [f"- 与请求目标相差 {history['shortfall']} 根；数据源返回长度或上市时间可能有限，"
                      "不填补、不拼接不同复权口径的数据；是否足够以各观察窗所需样本数为准。"]
    diagnostic = wy.get("diagnostics")
    if diagnostic:
        lines += ["", f"- 主规则需要至少 {diagnostic['required']} 根完整日线，"
                  f"现有 {diagnostic['available']} 根，缺少 {diagnostic['missing']} 根。"]
        if diagnostic["checks"]:
            lines += ["", "| 箱体条件 | 实测值 | 要求 | 判断 |",
                      "|------|------|------|------|"]
            for check in diagnostic["checks"]:
                lines.append(f"| {check['name']} | {check['actual']:.2f}{check['unit']} | "
                             f"{check['operator']} {check['limit']:.2f}{check['unit']} | "
                             f"{'通过' if check['passed'] else '未通过'} |")
        if diagnostic["failed"]:
            lines += ["", "**未识别原因**：" + "、".join(diagnostic["failed"]) + "未通过；"
                      "当前已有足够日线用于主规则，增加历史数据不能改变这段行情的实际形态。"]
        if diagnostic["missing"]:
            lines += ["", "**数据不足**：需补足完整日线后才能判断；新上市标的可能尚无足够历史。"]
        lines += ["", "**较长周期交叉观察**（截至最新完整交易日前一日，不替代主规则及突破确认）：", "",
                  "| 观察窗 | 样本 | 宽度 / 漂移 | 上沿 / 下沿测试 | 结果 |",
                  "|------|------|------|------|------|"]
        for item in diagnostic["windows"]:
            observed = item["box"]
            if observed:
                lines.append(f"| {item['window']} 日 | 足够 | {observed['width_pct']:.2f}% / "
                             f"{observed['drift_pct']:.2f}% | {observed['upper_tests']} / "
                             f"{observed['lower_tests']} | {'候选满足' if observed['qualified'] else '未满足'} |")
            else:
                lines.append(f"| {item['window']} 日 | 需 {item['required']} 根，"
                             f"现有 {item['available']} 根 | — | — | 样本不足 |")
    metrics = wy.get("metrics", {})
    if metrics:
        vr = metrics["volume_ratio"]
        lines += [f"- 当前量 / 前 20 日均量：**{f'{vr:.2f}' if vr is not None else '数据不足'}**；"
                  f"涨跌幅 {metrics['return_pct']:+.2f}%；"
                  f"上影占振幅 {metrics['upper_wick_fraction']:.1%}。"]
    if wy.get("breakout_date"):
        lines += [f"- JOC 候选日期：{wy['breakout_date']}；"
                  f"LPS 候选日期：{wy.get('retest_date') or '尚未出现'}。"]
    lines += [""] + [f"- {safe(text)}" for text in wy["signals"]]
    lines += ["", "**纪律检查**：", "",
              "- 不把两日反弹等同于吸筹完成，不因评分提高而自动重仓补仓。",
              "- 接近箱底时先核验是否放量破位；Spring 候选不是无条件不止损的理由。",
              "- 箱顶滞涨、长上影或量价背离时，复核持仓与反弹减仓计划。",
              f"- 右侧条件：{'候选满足，仍须人工复核风险与仓位' if wy['right_side_confirmed'] else '尚未形成可用的 JOC＋LPS 确认'}。",
              "- 威科夫仅作独立风险过滤，不向现有总分重复叠加量价分数。"]
    profile = wy.get("profile")
    if profile:
        lines += ["", "**用户设定纪律（固定价位备忘）**：", "",
                  f"- 来源：{safe(profile['source'])}。",
                  "- 基准日期与复权口径未确认，固定价位不与自动箱体混用、不触发自动交易。",
                  f"- 支撑 {profile['support']:.2f} 元；反弹阻力 "
                  f"{profile['resistance_low']:.2f}–{profile['resistance_high']:.2f} 元；"
                  f"右侧观察线 {profile['breakout']:.2f} 元。",
                  f"- {safe(profile.get('holdings_note', ''))}"]
        lines += [f"- {safe(text)}" for text in profile.get("discipline", [])]
    lines += [""] + [f"- {safe(text)}" for text in wy["notes"]]
    return lines


def render_report(payload):
    generated = payload["generated_at"]
    day = generated[:10]
    results = payload["results"]
    failures = payload["failures"]
    dry_run = payload["mode"] == "fetch"
    lines = [f"# 📊 股票分析日报 - {day.replace('-', '')}", "",
             f"*生成时间: {generated[:19].replace('T', ' ')}（北京时间）*", "", "---", "",
             f"# 🎯 {day} 决策仪表盘", "",
             f"> 共处理 **{len(results) + len(failures)}** 只股票 | 获取成功 **{len(results)}** | 失败 **{len(failures)}**", "",
             "> 本报告由本地规则计算生成，不使用 AI 或付费搜索。评分为启发式研究分数，"
             "不是胜率、收益预测或自动交易指令。", ""]
    regimes = {"trend_up": "价格站上 MA20 且均线斜率向上",
               "weak_rebound": "价格站上 MA20，但均线斜率尚未转正",
               "pullback": "价格跌至 MA20 下方，但均线仍向上",
               "trend_down": "价格低于 MA20 且均线斜率未向上"}
    if not dry_run:
        counts = {name: sum(label(r)[1] == name for r in results)
                  for name in ("趋势观察", "观望", "关注风险", "待复核")}
        lines += [f"> 🟢趋势观察:{counts['趋势观察']} 🟡观望:{counts['观望']} "
                  f"🔴关注风险:{counts['关注风险']} ⚠️待复核:{counts['待复核']}", ""]
    lines += ["## 📊 分析结果摘要", ""]
    universe = payload.get("universe", {})
    if universe.get("mode") == "stock_list":
        lines += ["> 标的范围：仅当前 STOCK_LIST 中未注释的代码；"
                  "每个代码的来源见同名 JSON 的 universe.sources。", ""]
    excluded = [item for item in universe.get("excluded", [])
                if item.get("source") != "STOCK_LIST"]
    if excluded:
        lines += ["**名单排除记录（未计入分析数量）**：", ""]
        lines += [f"- {safe(item['code'])}：{safe(item['reason'])}；来源 {safe(item['source'])}。"
                  for item in excluded]
        lines += [""]
    for r in results:
        if dry_run:
            lines.append(f"- **{safe(r['code'])}**：日线获取完成；缓存：{'是' if r['cached'] else '否'}")
        else:
            icon, action = label(r)
            wy_state = r.get("wyckoff", {}).get("state", "未计算")
            lines.append(f"{icon} **{safe(r['name'])}({safe(r['code'])})**：{action} | "
                         f"研究评分 {r['research_score']}/100 | {regimes[r['regime']]} | "
                         f"威科夫：{safe(wy_state)}  ")
    for r in results:
        if dry_run:
            continue
        icon, action = label(r)
        ma = r["ma"]
        # Accept both live Python dictionaries and JSON-reloaded dictionaries.
        ma = {int(k): v for k, v in ma.items()}
        ratio = r["volume_ratio_previous5"]
        bias = (r["close"] / ma[5] - 1) * 100
        components = r["components"]
        source = {"tencent": "腾讯财经", "eastmoney": "东方财富"}.get(r["source"], safe(r["source"]))
        currency = "港元" if len(r["code"]) == 5 else "人民币元"
        conclusion = (f"数据质量待复核；当前形态为：{regimes[r['regime']]}，暂不据此形成交易结论。"
                      if action == "待复核" else
                      f"{regimes[r['regime']]}；"
                      + ("价格已触及趋势或波动风险条件，优先检查持仓风险。" if action == "关注风险"
                         else "结合 MA60 与 ATR 参考线继续观察，避免仅凭分数交易。"))
        lines += ["", "---", "", f"## {icon} {safe(r['name'])} ({safe(r['code'])})", "",
                  "### 📌 核心结论", "", f"**{icon} {action}** | {regimes[r['regime']]}", "",
                  f"> **一句话决策**：{conclusion}", "",
                  "**⏰ 时效性**：仅反映下列数据日期的日线状态，下一完整交易日需重新评估。", "",
                  "### 📈 技术面与数据质量", "",
                  "| 指标 | 数值 |", "|------|------|",
                  f"| 行情日期 | {r['date']} |", f"| 数据源 | {source} |",
                  f"| 数据获取时间 | {safe(r['fetched_at'])} |",
                  f"| 使用缓存 | {'是，需复核' if r['cached'] else '否'} |",
                  f"| 复权口径 | {'前复权' if r['adjustment'] == 'qfq' else '未复权，需复核'} |",
                  f"| 收盘价 | {r['close']:.3f} {currency} |"]
        lines += [f"| MA{n} | {ma[n]:.3f} |" for n in (5, 10, 20, 60)]
        lines += [f"| MA20 近 6 日斜率 | {r['ma20_slope_pct']:+.2f}% |",
                  f"| MA5 乖离率 | {bias:+.2f}% |",
                  f"| ATR14 / 波动率 | {r['atr14']:.3f} / {r['atr_pct']:.2f}% |",
                  f"| RSI14（简单均值） | {r['rsi14_simple']:.1f} |",
                  f"| MACD 柱差（DIF−DEA） | {r['macd_histogram']:.4f} |",
                  f"| 当日量 / 前 5 日均量 | {f'{ratio:.2f}' if ratio is not None else '数据不足'} |", "",
                  "### 🧭 策略融合评分", "",
                  "| 维度 | 得分 | 上限 |", "|------|------|------|",
                  f"| 趋势：MA20、MA60、斜率 | {components['trend_45']} | 45 |",
                  f"| 动量：MACD、RSI | {components['momentum_25']} | 25 |",
                  f"| 量价配合 | {components['volume_15']} | 15 |",
                  f"| 波动与乖离风险 | {components['risk_15']} | 15 |",
                  f"| **合计** | **{r['research_score']}** | **100** |", "",
                  "### 🎯 观察点位", "",
                  f"- MA20 趋势参考：**{ma[20]:.3f}**；MA60 中期参考：**{ma[60]:.3f}**。",
                  f"- ATR 吊灯参考：**{r['chandelier_reference']:.3f}**。",
                  "- 以上为指标参考线，不是明确买入价、目标价或基于持仓维护的移动止损单。", "",
                  "### ✅ 操作检查清单", ""]
        checks = [(ma[5] > ma[10] > ma[20], "MA5 > MA10 > MA20 多头排列"),
                  (r["close"] >= ma[60], "收盘价位于 MA60 上方"),
                  (bias <= 5, "MA5 正乖离不超过 5%"),
                  (r["close"] > r["chandelier_reference"], "收盘价高于吊灯参考线"),
                  (r["status"] == "ok", "数据口径与时效检查通过")]
        lines += [f"- {'✅' if passed else '⚠️'} {text}" for passed, text in checks]
        lines += ["", "### ⚠️ 风险提示", ""]
        lines += [f"- {warning_text(w)}" for w in r["warnings"]] or ["- 本轮未触发预设告警；不代表不存在风险。"]
        lines += ["- 未纳入财报、公告、估值和新闻，无法确认基本面或突发事件风险。",
                  "- 规则权重未经样本外回测校准；趋势与动量可能相关，不应把分项视为独立证据。"]
        if r.get("source_errors"):
            lines += ["", "**数据源切换记录**：", ""] + [
                f"- {safe(error)}" for error in r["source_errors"]]
        lines += wyckoff_section(r)
    if failures:
        lines += ["", "---", "", "## ❌ 获取或分析失败", "",
                  "以下标的未生成有效分析，不参与研究评分：", ""]
        lines += [f"- **{safe(r['code'])}**：{safe(r['error'])}" for r in failures]
    lines += ["", "---", "", "*说明：成交量仅在同一数据源内比较；价格使用上市地币种。"
              "前复权历史可能随公司行动变化。历史指标不保证未来表现。*", ""]
    return "\n".join(lines)
