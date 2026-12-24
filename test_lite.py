import unittest
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.lite import (CN, HISTORY_BARS, analyze, configured_stocks,
                      configured_exclusions, fetch, stock_universe, symbol, validate_bars)
from src.wyckoff import analyze_wyckoff, load_settings
from src.lite_report import render_report, label
from src.stock_list import load_stock_list_text, parse_stock_list


class LiteTests(unittest.TestCase):
    def test_quoted_multiline_stock_list_excludes_full_comment_lines(self):
        with TemporaryDirectory() as folder:
            env_path = Path(folder) / ".env"
            env_path.write_text(
                'STOCK_LIST="600519,#贵州茅台\n#601318,#中国平安\n'
                '# 000001,#平安银行\n300750,#宁德时代\n"\n',
                encoding="utf-8")
            with patch.dict("os.environ", {"STOCK_LIST": ""}):
                text = load_stock_list_text(Path(folder))
            active, excluded = parse_stock_list(text)
            self.assertEqual(active, ["600519", "300750"])
            self.assertEqual(excluded, {"601318", "000001"})


    def test_comment_exclusions_hidden_from_report(self):
        report = render_report({
            "generated_at": datetime.now(CN).isoformat(), "results": [], "failures": [],
            "mode": "local_research", "universe": {"excluded": [
                {"code": "601318", "source": "STOCK_LIST", "reason": "被 # 注释，排除分析"},
                {"code": "bad", "source": "report_old.md", "reason": "代码错误"}]}})
        self.assertNotIn("被 # 注释", report)
        self.assertNotIn("601318", report)
        self.assertNotIn("来源 STOCK_LIST", report)
        self.assertIn("代码错误", report)

    def test_wechat_config_missing_and_utf8_chunks(self):
        from src.lite_notify import chunks_utf8, send_wechat
        text = "中文测试" * 2500
        chunks = chunks_utf8(text, 3800)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(len(chunk.encode("utf-8")) <= 3800 for chunk in chunks))
        with patch("src.lite_notify.notification_config", return_value={
                "WECHAT_WEBHOOK_URL": "", "WECHAT_MSG_TYPE": ""}), \
                patch("src.lite_notify.post_json") as post:
            self.assertEqual(send_wechat({}, "", Path("."))["status"], "not_configured")
            post.assert_not_called()

    def test_notification_switches_load_from_env_file(self):
        from src.lite_notify import notification_config
        with TemporaryDirectory() as folder:
            env_path = Path(folder) / ".env"
            env_path.write_text("WECHAT_PUSH_ENABLED=false\nWECHAT_PUSH_FULL_REPORT=true\n",
                                encoding="utf-8")
            with patch.dict("os.environ", {}, clear=True):
                config = notification_config(Path(folder))
        self.assertEqual(config["WECHAT_PUSH_ENABLED"], "false")
        self.assertEqual(config["WECHAT_PUSH_FULL_REPORT"], "true")

    def test_push_switch_disables_delivery_and_full_report_switch_appends_markdown(self):
        from src.lite_notify import send_wechat
        payload = {"generated_at": "2026-12-24T19:00:00+08:00", "results": [], "failures": []}
        config = {"WECHAT_PUSH_ENABLED": "false", "WECHAT_PUSH_FULL_REPORT": "true",
                  "WECHAT_PUSH_MODE": "webhook", "WECHAT_WEBHOOK_URL": "https://example.test/hook",
                  "WECHAT_MSG_TYPE": "markdown"}
        with patch("src.lite_notify.notification_config", return_value=config), \
                patch("src.lite_notify.post_json") as post:
            result = send_wechat(payload, "# Full report\n完整报告正文", Path("."))
            self.assertEqual(result["status"], "disabled")
            post.assert_not_called()

        config["WECHAT_PUSH_ENABLED"] = "true"
        with patch("src.lite_notify.notification_config", return_value=config), \
                patch("src.lite_notify.post_json", return_value={"errcode": 0}) as post:
            result = send_wechat(payload, "# Full report\n完整报告正文", Path("."))
        self.assertEqual(result["status"], "sent")
        sent_text = "\n".join(call.args[1]["markdown"]["content"] for call in post.call_args_list)
        self.assertIn("# Full report\n完整报告正文", sent_text)

    def test_smart_bot_requires_chat_target_and_sends_summary_when_configured(self):
        from src.lite_notify import send_wechat
        payload = {"generated_at": "2026-12-24T19:00:00+08:00", "results": [], "failures": []}
        config = {"WECHAT_WEBHOOK_URL": "", "WECHAT_MSG_TYPE": "",
                  "WECHAT_BOT_ID": "bot-id", "WECHAT_BOT_SECRET": "secret", "WECHAT_CHAT_ID": ""}
        with patch("src.lite_notify.notification_config", return_value=config), \
                patch("src.lite_notify.send_smart_bot_messages") as deliver:
            result = send_wechat(payload, "", Path("."))
            self.assertEqual(result["status"], "not_configured")
            deliver.assert_not_called()

        config["WECHAT_CHAT_ID"] = "target-chat"
        with patch("src.lite_notify.notification_config", return_value=config), \
                patch("src.lite_notify.wechat_summary", return_value="摘要内容"), \
                patch("src.lite_notify.send_smart_bot_messages", return_value=(1, 1)) as deliver:
            result = send_wechat(payload, "", Path("."))
            self.assertEqual(result["status"], "sent")
            deliver.assert_called_once_with("bot-id", "secret", "target-chat", "摘要内容")

    def test_webhook_mode_is_selected_even_when_smart_bot_is_also_configured(self):
        from src.lite_notify import send_wechat
        config = {"WECHAT_PUSH_MODE": "webhook", "WECHAT_WEBHOOK_URL": "https://example.test/hook",
                  "WECHAT_MSG_TYPE": "markdown",
                  "WECHAT_BOT_ID": "bot-id", "WECHAT_BOT_SECRET": "secret", "WECHAT_CHAT_ID": ""}
        with patch("src.lite_notify.notification_config", return_value=config), \
                patch("src.lite_notify.wechat_summary", return_value="摘要内容"), \
                patch("src.lite_notify.post_json", return_value={"errcode": 0}) as post, \
                patch("src.lite_notify.send_smart_bot_messages") as smart_bot:
            result = send_wechat({"generated_at": "2026-12-24T19:00:00+08:00", "results": [], "failures": []},
                                 "", Path("."))
            self.assertEqual(result["status"], "sent")
            self.assertEqual(result["channel"], "wechat")
            post.assert_called_once()
            smart_bot.assert_not_called()

    def test_wechat_send_and_partial_failure(self):
        from src.lite_notify import send_wechat
        config = {"WECHAT_WEBHOOK_URL": "https://example.test/hook",
                  "WECHAT_MSG_TYPE": "markdown"}
        with patch("src.lite_notify.notification_config", return_value=config), \
                patch("src.lite_notify.wechat_summary", return_value="中" * 2500), \
                patch("src.lite_notify.post_json", side_effect=[{"errcode": 0}, {"errcode": 0}]) as post:
            result = send_wechat({}, "", Path("."))
            self.assertEqual(result["status"], "sent")
            self.assertEqual(result["sent"], 2)
            for call in post.call_args_list:
                content = call.args[1]["markdown"]["content"]
                self.assertLessEqual(len(content.encode("utf-8")), 4000)
        with patch("src.lite_notify.notification_config", return_value=config), \
                patch("src.lite_notify.wechat_summary", return_value="中" * 2500), \
                patch("src.lite_notify.post_json", side_effect=[{"errcode": 0}, TimeoutError()]) as post:
            result = send_wechat({}, "", Path("."))
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["sent"], 1)
            self.assertEqual(post.call_count, 2)

    def test_stock_list_comments_override_default_and_explicit(self):
        text = "\n#sh600036,#招商银行\n300394,#天孚通信\n#510300,#ETF\n00700,#腾讯\n"
        with patch("src.lite.stock_list_text", return_value=text):
            self.assertEqual(configured_stocks(), ["300394", "00700"])
            self.assertEqual(configured_exclusions(), {"600036", "510300"})
            codes, manifest = stock_universe()
            self.assertEqual(codes, ["00700", "300394"])
            self.assertEqual(manifest["mode"], "stock_list")
            self.assertEqual(manifest["sources"], {
                "00700": ["STOCK_LIST"], "300394": ["STOCK_LIST"]})
            self.assertEqual(len(manifest["excluded"]), 2)
            self.assertEqual(stock_universe("600036,300394,510300")[0], ["300394"])
        with patch("src.lite.stock_list_text", return_value="#600036"):
            self.assertEqual(configured_stocks(), [])
        with patch("src.lite.stock_list_text", return_value="600036,#银行 00700"):
            self.assertEqual(configured_exclusions(), set())

    def test_default_universe_reads_env_without_history_file(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text('STOCK_LIST="300394\n#600036\n00700\n"\n', encoding="utf-8")
            with patch.dict("os.environ", {"STOCK_LIST": ""}), patch("src.lite.ROOT", root):
                codes, manifest = stock_universe()
            self.assertEqual(codes, ["00700", "300394"])
            self.assertEqual(manifest["mode"], "stock_list")
            self.assertEqual(manifest["excluded"][0]["code"], "600036")

    def test_empty_stock_list_does_not_fall_back_to_builtin_or_history(self):
        with TemporaryDirectory() as folder:
            with patch.dict("os.environ", {"STOCK_LIST": ""}), \
                    patch("src.lite.ROOT", Path(folder)):
                codes, manifest = stock_universe()
        self.assertEqual(codes, [])
        self.assertEqual(manifest["sources"], {})

    def test_box_diagnostics_distinguish_shape_and_short_history(self):
        result = analyze_wyckoff(self.data()["bars"])
        diagnostic = result["diagnostics"]
        self.assertEqual(diagnostic["missing"], 0)
        self.assertIn("首尾五日均价漂移绝对值", diagnostic["failed"])
        self.assertIsNone(diagnostic["windows"][-1]["box"])
        short = analyze_wyckoff(self.box_bars()[:20])
        self.assertEqual(short["state"], "样本不足")
        self.assertEqual(short["diagnostics"]["missing"], 21)
        result = analyze(self.data())
        report = render_report({"generated_at": datetime.now(CN).isoformat(),
                                "results": [result], "failures": [], "mode": "local_research"})
        self.assertIn("未识别原因", report)
        self.assertIn("较长周期交叉观察", report)

    def box_bars(self):
        data = self.data(flat=True)["bars"]
        return [dict(b, open=10, close=10, high=11, low=9, volume=100) for b in data]

    def append_bar(self, bars, **values):
        day = datetime.strptime(bars[-1]["date"], "%Y-%m-%d") + timedelta(days=1)
        bar = dict(bars[-1], date=day.strftime("%Y-%m-%d"))
        bar.update(values)
        bars.append(bar)

    def test_wyckoff_breakout_requires_later_retest(self):
        bars = self.box_bars()
        self.append_bar(bars, open=10, close=11.5, high=11.7, low=10, volume=200)
        first = analyze_wyckoff(bars)
        self.assertFalse(first["right_side_confirmed"])
        self.assertEqual(first["box"]["high"], 11)
        self.append_bar(bars, open=11.05, close=11.3, high=11.4, low=10.95, volume=60)
        confirmed = analyze_wyckoff(bars)
        self.assertTrue(confirmed["right_side_confirmed"])
        self.assertNotEqual(confirmed["breakout_date"], confirmed["retest_date"])
        self.assertEqual(confirmed["box"]["high"], 11)
        self.assertFalse(analyze_wyckoff(bars, quality_ok=False)["right_side_confirmed"])
        self.append_bar(bars, open=11.1, close=10.5, high=11.2, low=10.4, volume=200)
        failed = analyze_wyckoff(bars)
        self.assertFalse(failed["right_side_confirmed"])
        self.assertTrue(failed["block_positive"])
        self.assertEqual(failed["state"], "突破失效")

    def test_wyckoff_supply_breakdown_and_spring(self):
        bars = self.box_bars()
        self.append_bar(bars, open=10, close=10.1, high=11.5, low=9.9, volume=250)
        result = analyze_wyckoff(bars)
        self.assertTrue(result["block_positive"])
        self.assertTrue(any("努力与结果背离" in s for s in result["signals"]))
        bars = self.box_bars()
        self.append_bar(bars, open=9.5, close=8.7, high=9.6, low=8.5, volume=220)
        self.assertEqual(analyze_wyckoff(bars)["state"], "箱底放量破位候选")
        bars = self.box_bars()
        self.append_bar(bars, open=9, close=9.7, high=10, low=8.7, volume=90)
        result = analyze_wyckoff(bars)
        self.assertEqual(result["state"], "Spring 候选，等待后续测试")
        self.assertFalse(result["right_side_confirmed"])

    def test_wyckoff_no_base_or_zero_volume_no_confirmation(self):
        bars = self.data()["bars"]
        self.assertFalse(analyze_wyckoff(bars)["box"]["qualified"])
        zero = [dict(b, volume=0) for b in self.box_bars()]
        result = analyze_wyckoff(zero)
        self.assertTrue(result["block_positive"])
        self.assertFalse(result["right_side_confirmed"])

    def test_wyckoff_report_json_without_personal_profile(self):
        import json
        settings = load_settings(Path(__file__).parent / "wyckoff_rules.json")
        data = self.data()
        data["code"] = "600036"
        result = analyze(data, wyckoff_settings=settings)
        payload = json.loads(json.dumps({
            "generated_at": datetime.now(CN).isoformat(), "results": [result],
            "failures": [], "mode": "local_research"}))
        report = render_report(payload)
        for text in ("威科夫三大定律", "供需定律", "因果定律"):
            self.assertIn(text, report)
        self.assertNotIn("固定价位备忘", report)
        result.update(status="ok", close=100, research_score=90, regime="trend_up")
        result["wyckoff"]["block_positive"] = True
        self.assertEqual(label(result)[1], "观望")

    def data(self, flat=False):
        now = datetime.now(CN)
        bars = []
        for i in range(90):
            px = 10 if flat else 10 + i / 10
            bars.append({"date": (now.date() - timedelta(days=90 - i)).isoformat(),
                         "open": px, "close": px, "high": px + 1,
                         "low": px - 1, "volume": 100})
        return {"bars": bars, "code": "00700", "name": "test", "source": "test",
                "cached": False, "adjustment": "qfq", "fetched_at": now.isoformat()}

    def test_hk_mapping_and_invalid_code(self):
        self.assertEqual(symbol("hk00700"), ("00700", "hk00700", "116.00700"))
        self.assertEqual(symbol("600036")[1], "sh600036")
        with self.assertRaises(ValueError):
            symbol("000630300488")

    def test_flat_indicators(self):
        result = analyze(self.data(flat=True))
        self.assertEqual(result["rsi14_simple"], 50)
        self.assertEqual(result["macd_histogram"], 0)
        self.assertAlmostEqual(result["atr14"], 2)
        self.assertEqual(result["volume_ratio_previous5"], 1)

    def test_cache_and_short_history_not_success(self):
        data = self.data()
        data["cached"] = True
        self.assertEqual(analyze(data)["status"], "review_required")
        data["bars"] = data["bars"][:10]
        with self.assertRaises(ValueError):
            analyze(data)

    def test_bad_prices_rejected(self):
        bars = self.data()["bars"]
        bars[-1]["close"] = float("nan")
        with self.assertRaises(ValueError):
            validate_bars(bars)

    def test_provisional_bar_excluded(self):
        data = self.data()
        now = datetime.now(CN).replace(hour=14)
        last = dict(data["bars"][-1], date=now.date().isoformat(),
                    open=999, close=999, high=1000, low=998)
        data["bars"].append(last)
        result = analyze(data, now)
        self.assertNotEqual(result["date"], now.date().isoformat())
        self.assertLess(result["close"], 999)
        self.assertIn("Today's unfinished bar excluded", result["warnings"])

    def test_volume_baseline_excludes_current_bar(self):
        data = self.data()
        data["bars"][-1]["volume"] = 1000
        self.assertEqual(analyze(data)["volume_ratio_previous5"], 10)

    def test_eastmoney_fallback_and_stale_status(self):
        data = self.data()
        rows = [",".join(str(b[k]) for k in ("date", "open", "close", "high", "low", "volume"))
                for b in data["bars"]]
        response = {"data": {"name": "test", "klines": rows}}
        with TemporaryDirectory() as folder:
            with patch("src.lite.request_json", side_effect=[TimeoutError("test"), response]):
                result = fetch("600036", Path(folder))
            self.assertEqual(result["source"], "eastmoney")
            self.assertEqual(result["adjustment"], "qfq")
        future = datetime.now(CN) + timedelta(days=10)
        self.assertEqual(analyze(data, future)["status"], "review_required")

    def test_fallback_cache_offline_and_corruption(self):
        rows = [[b[k] for k in ("date", "open", "close", "high", "low", "volume")]
                for b in self.data()["bars"]]
        response = {"data": {"hk00700": {"qfqday": rows}}}
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            with patch("src.lite.request_json", return_value=response) as request:
                first = fetch("00700", directory)
                self.assertIn(str(HISTORY_BARS), request.call_args.args[0])
                self.assertEqual(first["requested_bars"], HISTORY_BARS)
            self.assertFalse(first["cached"])
            with patch("src.lite.request_json", side_effect=TimeoutError("test")) as request:
                second = fetch("00700", directory)
                self.assertTrue(second["cached"])
                self.assertEqual(request.call_count, 2)
            with patch("src.lite.request_json") as request:
                self.assertTrue(fetch("00700", directory, offline=True)["cached"])
                request.assert_not_called()
            (directory / "00700.json").write_text("invalid", encoding="utf-8")
            with self.assertRaises(ValueError):
                fetch("00700", directory, offline=True)


if __name__ == "__main__":
    unittest.main()
