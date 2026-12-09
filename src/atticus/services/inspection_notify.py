"""巡检结果通知：将执行结果拼成 Markdown 文案，调用告警平台接口推送群与个人。

使用同步 httpx.Client 发送请求，避免在 executor 的 asyncio.run() 场景下
AsyncClient.aclose() 在 event loop 关闭后被 gc 触发导致 RuntimeError。
"""

import asyncio
import logging
from typing import List, Optional

import httpx

from atticus.infra import dynamic_settings

logger = logging.getLogger(__name__)

ALERT_NOTIF_BASE = "https://alert-api.yangqianguan.com"
SEND_WECHAT_TO_GROUP_PATH = "/alertNotif/sendWechatToGroup"
SEND_WECHAT_TO_SINGLE_PATH = "/alertNotif/sendWechatToSingle"
NOTIFY_TIMEOUT = 15.0

WEWORK_LINK = "[{text}]({url})"


def _app_public_base() -> str:
    """前端可访问根 URL，未配置时返回空。"""
    return (getattr(dynamic_settings, "atticus_admin_url", None) or "").strip().rstrip("/")


def _inspection_task_config_url(task_id: str) -> Optional[str]:
    base = _app_public_base()
    if not base:
        return None
    from urllib.parse import quote

    return f"{base}/inspection/tasks/{quote(task_id, safe='')}"


def _inspection_history_url(trace_id: str) -> Optional[str]:
    base = _app_public_base()
    if not base:
        return None
    from urllib.parse import quote

    return f"{base}/inspection/history?traceId={quote(trace_id, safe='')}"


def build_inspection_notify_content(
    task_name: str,
    task_id: str,
    trace_id: str,
    summary: Optional[str] = None,
    is_error: bool = False,
) -> str:
    """将巡检执行结果拼成企业微信 Markdown 通知文案。

    企微 Markdown 仅支持：加粗、链接、引用、<font color> 颜色标签。
    不支持表格、代码块、列表等，因此通知只发摘要 + 查看详情链接。
    """
    history_url = _inspection_history_url(trace_id)
    task_config_url = _inspection_task_config_url(task_id)

    if is_error:
        title = '**巡检异常** <font color="warning">异常</font>'
    else:
        title = '[<font color="info">Atticus</font>] **巡检完成**'

    if task_config_url:
        task_link = WEWORK_LINK.format(text="任务详情", url=task_config_url)
        name_part = f"**{task_name}**（{task_link}）"
    else:
        name_part = f"**{task_name}**"

    lines = [
        title,
        f"> **任务**：{name_part}",
        "",
    ]

    if summary:
        lines.append(summary.strip())
    elif is_error:
        lines.append('<font color="warning">执行过程中发生异常，请查看详情。</font>')
    else:
        lines.append('<font color="comment">摘要生成失败，请查看完整报告。</font>')

    if history_url:
        lines.append("")
        lines.append(WEWORK_LINK.format(text="📋 查看完整报告", url=history_url))

    return "\n".join(lines)


def _get_base_url() -> str:
    """通知接口 base URL，未配置时用默认。"""
    base = getattr(dynamic_settings, "alert_api_base_url", "").strip().rstrip("/")
    return base or ALERT_NOTIF_BASE


def _send_wechat_to_group_sync(content: str, group_id: str) -> bool:
    """同步调用 sendWechatToGroup：群通知。使用 sync Client 避免 loop 关闭后 aclose 报错。"""
    url = f"{_get_base_url()}{SEND_WECHAT_TO_GROUP_PATH}"
    try:
        payload: dict = {"content": content}
        try:
            payload["groupId"] = int(group_id)
        except (TypeError, ValueError):
            payload["groupId"] = group_id
        logger.info(
            "inspection notify: sendWechatToGroup request, group_id=%s, url=%s", group_id, url
        )
        with httpx.Client(timeout=NOTIFY_TIMEOUT) as client:
            r = client.post(url, json=payload)
            logger.info(
                "inspection notify: sendWechatToGroup response, group_id=%s, status=%s, body=%s",
                group_id,
                r.status_code,
                r.text[:500],
            )
            r.raise_for_status()
        return True
    except Exception as e:
        logger.warning("inspection notify: sendWechatToGroup failed, group_id=%s: %s", group_id, e)
        return False


def _send_wechat_to_single_sync(content: str, emails: List[str]) -> bool:
    """同步调用 sendWechatToSingle：个人通知。userIds 参数传邮箱列表。使用 sync Client 避免 loop 关闭后 aclose 报错。"""
    if not emails:
        logger.info("inspection notify: sendWechatToSingle skipped, empty emails")
        return True
    url = f"{_get_base_url()}{SEND_WECHAT_TO_SINGLE_PATH}"
    try:
        payload: dict = {
            "groupId": 0,
            "userIds": [str(e).strip() for e in emails],
            "content": content,
        }
        logger.info(
            "inspection notify: sendWechatToSingle request, userIds(emails)=%s, url=%s",
            emails,
            url,
        )
        with httpx.Client(timeout=NOTIFY_TIMEOUT) as client:
            r = client.post(url, json=payload)
            logger.info(
                "inspection notify: sendWechatToSingle response, status=%s, body=%s",
                r.status_code,
                r.text[:500],
            )
            r.raise_for_status()
        return True
    except Exception as e:
        logger.warning("inspection notify: sendWechatToSingle failed, emails=%s: %s", emails, e)
        return False


def _send_webhook_sync(content: str, webhook_url: str) -> bool:
    """同步调用企微机器人 webhook 发送 markdown 消息。"""
    try:
        payload = {
            "msgtype": "markdown",
            "markdown": {"content": content},
        }
        logger.info("inspection notify: webhook request, url=%s", webhook_url)
        with httpx.Client(timeout=NOTIFY_TIMEOUT) as client:
            r = client.post(webhook_url, json=payload)
            logger.info(
                "inspection notify: webhook response, url=%s, status=%s, body=%s",
                webhook_url,
                r.status_code,
                r.text[:500],
            )
            r.raise_for_status()
        return True
    except Exception as e:
        logger.warning("inspection notify: webhook failed, url=%s: %s", webhook_url, e)
        return False


async def send_inspection_notify(
    content: str,
    group_id: Optional[str] = None,
    user_ids: Optional[List[str]] = None,
    webhook_urls: Optional[List[str]] = None,
) -> None:
    """根据配置发送群通知、个人通知和/或 webhook 通知。"""
    logger.info(
        "send_inspection_notify: group_id=%r, emails=%r, webhooks=%r",
        group_id,
        user_ids,
        webhook_urls,
    )
    if group_id:
        gid = str(group_id).strip()
        if gid:
            await asyncio.to_thread(_send_wechat_to_group_sync, content, gid)
    if user_ids:
        emails = [str(u).strip() for u in user_ids if str(u).strip()]
        logger.info("send_inspection_notify: filtered emails=%r (from raw %r)", emails, user_ids)
        if emails:
            await asyncio.to_thread(_send_wechat_to_single_sync, content, emails)
        else:
            logger.warning(
                "send_inspection_notify: all notify_persons empty after strip, skip single notify"
            )
    if webhook_urls:
        for url in webhook_urls:
            url = str(url).strip()
            if url:
                await asyncio.to_thread(_send_webhook_sync, content, url)
