"""Redis 多轮对话记忆端到端验收脚本。

仅依赖 Python 标准库，使用随机 session_id 依次验证：
1. 第 1 轮 SSE 对话告知特定身份和工号；
2. 第 2 轮 SSE 对话追问身份与工号，验证模型记住上下文；
3. 调用 GET 历史接口核对 Redis 中保存的消息条数；
4. 调用 DELETE 接口清理测试产生的临时会话。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_memory.py
"""

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE_URL = "http://127.0.0.1:8000"
STREAM_URL = f"{BASE_URL}/api/v1/chat/stream"

ROUND_1_MESSAGE = "我是芜湖供应链部的采购专员，工号 9527，请记住，只回复收到即可"
ROUND_2_MESSAGE = "我刚才说我在哪个部门、工号是多少？"


def send_sse_round(session_id: str, round_no: int, message: str) -> str:
    """向流式对话接口发送单轮消息，在终端实时打印并返回完整回复。"""
    payload = json.dumps(
        {"session_id": session_id, "message": message},
        ensure_ascii=False,
    ).encode("utf-8")

    request = urllib.request.Request(
        url=STREAM_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        },
        method="POST",
    )

    print(f"\n--- 第 {round_no} 轮对话 ---")
    print(f"提问：{message}")
    print("回复：", end="", flush=True)

    chunks: list[str] = []
    with urllib.request.urlopen(request, timeout=60) as response:
        for raw_line in response:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue

            data_str = line[len("data:") :].strip()
            if data_str == "[DONE]":
                print()
                return "".join(chunks)

            try:
                event = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            if "error" in event:
                print(f"\n[服务端返回错误] {event['error']}")
                raise RuntimeError(event["error"])

            content = event.get("content")
            if content:
                chunks.append(content)
                print(content, end="", flush=True)

    print()
    return "".join(chunks)


def request_json(method: str, url: str) -> dict:
    """发送普通 JSON HTTP 请求（用于查询与清理历史记录）。"""
    request = urllib.request.Request(
        url=url,
        headers={"Accept": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        body = response.read().decode("utf-8", errors="replace")
        return json.loads(body)


def main() -> None:
    """执行完整两轮记忆测试并清理临时会话。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    session_id = f"test-memory-{uuid.uuid4().hex[:8]}"
    history_url = f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(session_id, safe='')}"
    print(f"=== 开始多轮对话记忆验收 (session_id={session_id}) ===")

    try:
        # 第 1 轮：写入身份与工号上下文
        send_sse_round(session_id, 1, ROUND_1_MESSAGE)

        # 第 2 轮：追问历史信息，验证多轮记忆生效
        send_sse_round(session_id, 2, ROUND_2_MESSAGE)

        # 第 3 步：查询 Redis 历史接口，核对持久化条数（2 轮应为 4 条消息）
        print("\n--- 查询 Redis 会话历史 ---")
        history_data = request_json("GET", history_url)
        print(f"Redis 中保存的消息条数：{history_data.get('count')}（预期为 4）")
        for idx, msg in enumerate(history_data.get("messages", []), start=1):
            print(f"  [{idx}] {msg.get('role')}: {msg.get('content')}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"\n[请求失败] HTTP {exc.code}: {body}")
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"\n[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
        sys.exit(1)
    except RuntimeError:
        sys.exit(1)
    finally:
        # 第 4 步：无论验收过程是否报错，均尝试清理本次测试产生的临时会话
        print("\n--- 清理测试会话 ---")
        try:
            clear_data = request_json("DELETE", history_url)
            print(f"清理结果：cleared={clear_data.get('cleared')}，{clear_data.get('message')}")
        except Exception as exc:
            print(f"[清理提醒] 调用 DELETE 清理测试会话失败：{exc}")

    print("\n=== 多轮对话记忆验收结束 ===")


if __name__ == "__main__":
    main()
