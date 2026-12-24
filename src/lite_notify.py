"""Explicit WeChat delivery using existing configuration and the standard library."""
import json
import os
import asyncio
from dotenv import dotenv_values
from urllib.request import Request, urlopen


def notification_config(root):
    keys = ("WECHAT_PUSH_ENABLED", "WECHAT_PUSH_FULL_REPORT", "WECHAT_PUSH_MODE",
            "WECHAT_WEBHOOK_URL", "WECHAT_MSG_TYPE", "WECHAT_BOT_ID",
            "WECHAT_BOT_SECRET", "WECHAT_CHAT_ID")
    defaults = {"WECHAT_PUSH_ENABLED": "true", "WECHAT_PUSH_FULL_REPORT": "false"}
    path = root / ".env"
    file_values = dotenv_values(path) if path.exists() else {}
    values = {}
    for key in keys:
        value = os.getenv(key)
        if value is None:
            value = file_values.get(key)
        if value is None:
            value = defaults.get(key, "")
        values[key] = (value or "").strip()
    return values


def post_json(url, payload):
    request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read(65536).decode("utf-8"))


def send_smart_bot_messages(bot_id, secret, chat_id, text):
    """Send UTF-8 sized Markdown chunks and wait for each WeCom receipt."""
    from aibot import WSClient, WSClientOptions

    chunks = chunks_utf8(text, 3500)

    class QuietLogger:
        def debug(self, *args):
            pass

        info = debug
        warn = debug
        error = debug

    async def deliver():
        client = WSClient(WSClientOptions(bot_id=bot_id, secret=secret,
                                          max_reconnect_attempts=0, request_timeout=20000,
                                          logger=QuietLogger()))
        authenticated = asyncio.Event()
        error = asyncio.get_running_loop().create_future()
        auth_wait = None

        def on_error(exc):
            if not error.done():
                error.set_result(type(exc).__name__)

        client.on("authenticated", authenticated.set)
        client.on("error", on_error)
        sent = 0
        try:
            await client.connect()
            auth_wait = asyncio.create_task(authenticated.wait())
            done, _ = await asyncio.wait((auth_wait, error), timeout=15,
                                         return_when=asyncio.FIRST_COMPLETED)
            if error in done:
                raise RuntimeError("企业微信认证失败")
            if auth_wait not in done:
                raise TimeoutError("企业微信认证超时")

            for index, chunk in enumerate(chunks, 1):
                content = f"({index}/{len(chunks)})\n{chunk}"
                ack = await asyncio.wait_for(client.send_message(
                    chat_id, {"msgtype": "markdown", "markdown": {"content": content}}), timeout=25)
                if ack.get("errcode") != 0:
                    raise RuntimeError("企业微信未确认消息")
                sent += 1
            return sent, len(chunks)
        finally:
            if auth_wait is not None and not auth_wait.done():
                auth_wait.cancel()
            client.disconnect()

    return asyncio.run(deliver())


def chunks_utf8(text, limit):
    chunks, current = [], ""
    for character in text:
        if len((current + character).encode("utf-8")) > limit:
            chunks.append(current)
            current = ""
        current += character
    if current:
        chunks.append(current)
    return chunks


def wechat_summary(payload, full_report_included=False):
    from src.lite_report import label, safe
    results, failures = payload["results"], payload["failures"]
    lines = [f"股票分析日报 {payload['generated_at'][:19].replace('T', ' ')}",
             f"共处理 {len(results) + len(failures)} 个标的；成功 {len(results)}，失败 {len(failures)}。",
             "研究规则观察，不是交易指令；待复核数据不能用于右侧确认。", ""]
    for result in results:
        _, action = label(result)
        lines.append(f"{safe(result['name'])}({result['code']})：{action}，"
                     f"{result['research_score']}分；威科夫：{result['wyckoff']['state']}。")
    if failures:
        lines += ["", "未生成分析：" + "、".join(r["code"] for r in failures)]
    lines += ["", "以下附完整中文报告。" if full_report_included else
              "本消息为全名单摘要；完整指标、箱体诊断与风险提示见本地中文报告。"]
    return "\n".join(lines)


def wechat_message(payload, report, include_full_report):
    summary = wechat_summary(payload, full_report_included=include_full_report)
    if include_full_report and (report or "").strip():
        return summary + "\n\n---\n\n" + report.strip()
    return summary


def send_wechat(payload, report, root):
    """Use only configured WeChat channels; never log URLs, tokens or response text."""
    config = notification_config(root)
    if config.get("WECHAT_PUSH_ENABLED", "true").lower() not in ("1", "true", "yes", "on"):
        return {"status": "disabled", "channel": "wechat",
                "message": "微信推送已由 WECHAT_PUSH_ENABLED 关闭。"}

    include_full_report = config.get("WECHAT_PUSH_FULL_REPORT", "false").lower() in (
        "1", "true", "yes", "on")

    bot_id = config.get("WECHAT_BOT_ID", "")
    secret = config.get("WECHAT_BOT_SECRET", "")
    chat_id = config.get("WECHAT_CHAT_ID", "")
    webhook = config.get("WECHAT_WEBHOOK_URL", "")
    mode = config.get("WECHAT_PUSH_MODE", "auto").lower() or "auto"
    if mode not in ("auto", "webhook", "smart_bot"):
        return {"status": "failed", "channel": "wechat", "message": "WECHAT_PUSH_MODE 配置无效。"}
    if mode == "auto":
        mode = "smart_bot" if bot_id or secret else "webhook" if webhook else "auto"

    if mode == "smart_bot":
        if not bot_id or not secret:
            return {"status": "failed", "channel": "wechat_smart_bot",
                    "message": "企业微信智能机器人配置不完整，需要 Bot ID 和 Secret。"}
        if not chat_id:
            return {"status": "not_configured", "channel": "wechat_smart_bot",
                    "message": "机器人凭据已配置；还缺 WECHAT_CHAT_ID（成员 userid 或群聊 chatid），未发送。"}
        try:
            content = wechat_message(payload, report, include_full_report)
            sent, total = send_smart_bot_messages(bot_id, secret, chat_id, content)
        except Exception as exc:
            return {"status": "failed", "channel": "wechat_smart_bot",
                    "message": f"企业微信智能机器人推送失败（{type(exc).__name__}），未自动重试。"}
        return {"status": "sent", "channel": "wechat_smart_bot", "sent": sent, "total": total,
                "message": "企业微信智能机器人已确认全部消息。"}
    if mode == "webhook" and not webhook:
        return {"status": "not_configured", "channel": "wechat",
                "message": "未配置 WECHAT_WEBHOOK_URL，微信推送未发送。"}
    if mode == "webhook":
        kind = config.get("WECHAT_MSG_TYPE", "").lower() or "markdown"
        if kind not in ("text", "markdown"):
            return {"status": "failed", "channel": "wechat", "message": "WECHAT_MSG_TYPE 配置无效。"}
        content = wechat_message(payload, report, include_full_report)
        chunks = chunks_utf8(content, 1900 if kind == "text" else 3800)
        sent = 0
        for index, chunk in enumerate(chunks, 1):
            content = f"({index}/{len(chunks)})\n{chunk}"
            try:
                result = post_json(webhook, {"msgtype": kind, kind: {"content": content}})
                if result.get("errcode") != 0:
                    raise ValueError("Provider rejected message")
            except Exception as exc:
                return {"status": "failed", "channel": "wechat", "sent": sent,
                        "total": len(chunks), "message": f"推送未全部完成（{type(exc).__name__}）；"
                        "未自动重试，避免重复发送。"}
            sent += 1
        return {"status": "sent", "channel": "wechat", "sent": sent, "total": len(chunks),
                "message": "企业微信群机器人接口已接受全部消息。"}
    if mode == "auto":
        return {"status": "not_configured", "message":
                "未配置可用的微信推送方式，消息未发送。"}
