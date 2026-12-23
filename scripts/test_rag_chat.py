"""企业知识库 RAG 流式对话端到端验收脚本。

仅依赖 Python 标准库，使用随机 session_id 运行 3 组典型实测：
1. 开 RAG 查制度（上海出差普通员工单住与两人合住住宿上限）；
2. 开 RAG 防幻觉（超纲题：年终奖发几个月、几号发）；
3. 开 RAG vs 关 RAG 对照（公司弹性打卡最晚几点上班）。

终端排版保持清爽，重点展示 AI 最终回答（参考文档仅一行列出文件名），
测试结束后核验 Redis 中保存的 user 消息为纯原始问题并自动清理全部测试会话。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_rag_chat.py
"""

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE_URL = "http://127.0.0.1:8000"
STREAM_URL = f"{BASE_URL}/api/v1/chat/stream"

Q1_POLICY = "我去上海出差，普通员工住酒店一晚报销上限是多少？如果两个人合住呢？"
Q2_OUT_OF_SCOPE = "公司年底发几个月年终奖？几号发？"
Q3_COMPARE = "公司弹性打卡最晚几点上班？"


def stream_chat_request(
    session_id: str,
    message: str,
    use_rag: bool,
    rag_top_k: int | None = None,
    retrieval_mode: str = "hybrid",
) -> tuple[str, list[dict] | None]:
    """向流式对话接口发送请求，实时打印 AI 回答，并返回 (完整回复, sources 事件负载)。"""
    body: dict = {
        "session_id": session_id,
        "message": message,
        "use_rag": use_rag,
    }
    if use_rag:
        body["retrieval_mode"] = retrieval_mode
        if rag_top_k is not None:
            body["rag_top_k"] = rag_top_k

    request = urllib.request.Request(
        url=STREAM_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        },
        method="POST",
    )

    sources_payload: list[dict] | None = None
    reply_chunks: list[str] = []

    print("AI 回答：", flush=True)
    with urllib.request.urlopen(request, timeout=90) as response:
        for raw_line in response:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue

            data_str = line[len("data:") :].strip()
            if data_str == "[DONE]":
                break

            try:
                event = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            if "error" in event:
                print(f"\n[服务端错误] {event['error']}")
                raise RuntimeError(event["error"])

            if "sources" in event:
                sources_payload = event["sources"]
                continue

            content = event.get("content")
            if content:
                reply_chunks.append(content)
                print(content, end="", flush=True)

    print()
    return "".join(reply_chunks).strip(), sources_payload


def request_json(method: str, url: str) -> dict:
    """发送普通 JSON HTTP 请求（用于查询与清理 Redis 会话历史）。"""
    request = urllib.request.Request(
        url=url,
        headers={"Accept": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def format_source_filenames(sources: list[dict] | None) -> str:
    """将溯源列表汇总为一行清爽的去重文件名展示。"""
    if not sources:
        return "无"
    seen: list[str] = []
    for item in sources:
        name = str(item.get("filename") or "").strip()
        if name and name not in seen:
            seen.append(name)
    return "、".join(seen) if seen else "无"


def main() -> None:
    """执行 3 组 RAG 对话验收、Redis 洁净度校验并自动清理测试会话。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    base_session = f"test-rag-{uuid.uuid4().hex[:8]}"
    # 场景 1、2 共用主会话验证多轮洁净度；场景 3 对照组各自独立会话，避免历史记忆互相干扰
    main_session = base_session
    compare_off_session = f"{base_session}-off"
    compare_on_session = f"{base_session}-on"
    all_sessions = [main_session, compare_off_session, compare_on_session]

    print(f"=== 开始 V0.2 RAG 流式对话端到端验收 (session_id={main_session}) ===")

    try:
        # 1. 开 RAG 查制度
        print("\n------------------------------------------------------------")
        print("[场景 1] 开 RAG 查制度（use_rag=True）")
        print(f"提问：{Q1_POLICY}")
        _, sources_1 = stream_chat_request(main_session, Q1_POLICY, use_rag=True)
        print(f"参考文档：{format_source_filenames(sources_1)}")

        # 2. 开 RAG 防幻觉（超纲题）
        print("\n------------------------------------------------------------")
        print("[场景 2] 开 RAG 防幻觉 - 超纲题（use_rag=True）")
        print(f"提问：{Q2_OUT_OF_SCOPE}")
        _, sources_2 = stream_chat_request(main_session, Q2_OUT_OF_SCOPE, use_rag=True)
        print(f"参考文档：{format_source_filenames(sources_2)}")

        # 3. 开 RAG vs 关 RAG 对照
        print("\n------------------------------------------------------------")
        print("[场景 3] 开 RAG vs 关 RAG 对照")
        print(f"提问：{Q3_COMPARE}")

        print("\n>>> 对照 A：关闭 RAG（use_rag=False）")
        _, sources_3_off = stream_chat_request(compare_off_session, Q3_COMPARE, use_rag=False)
        if sources_3_off is not None:
            raise AssertionError("use_rag=False 时不应推送 SSE sources 事件")

        print("\n>>> 对照 B：开启 RAG（use_rag=True）")
        _, sources_3_on = stream_chat_request(compare_on_session, Q3_COMPARE, use_rag=True)
        print(f"参考文档：{format_source_filenames(sources_3_on)}")

        # 4. 核验 Redis 会话历史中保存的 user 消息仅为纯原始问题（不含后台拼接的参考资料）
        print("\n------------------------------------------------------------")
        print("[Redis 记忆洁净度校验]")
        history_url = f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(main_session, safe='')}"
        history_data = request_json("GET", history_url)
        user_messages = [
            msg.get("content")
            for msg in history_data.get("messages", [])
            if msg.get("role") == "user"
        ]
        expected_users = [Q1_POLICY, Q2_OUT_OF_SCOPE]
        if user_messages != expected_users:
            raise AssertionError(
                f"Redis 保存的 user 消息与原始提问不一致！预期={expected_users}，实际={user_messages}"
            )
        print(f"校验通过：Redis 中共保存 {history_data.get('count')} 条消息，所有 user 消息均为纯原始问题，未混入参考资料。")
        for idx, text in enumerate(user_messages, start=1):
            print(f"  user[{idx}]：{text}")

    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"\n[请求失败] HTTP {exc.code}: {body}")
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"\n[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
        sys.exit(1)
    except (AssertionError, RuntimeError) as exc:
        print(f"\n[验收失败] {exc}")
        sys.exit(1)
    finally:
        print("\n------------------------------------------------------------")
        print("[清理测试会话]")
        for sid in all_sessions:
            clear_url = f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(sid, safe='')}"
            try:
                clear_res = request_json("DELETE", clear_url)
                print(f"  {sid}: cleared={clear_res.get('cleared')}（{clear_res.get('message')}）")
            except Exception as exc:
                print(f"  [清理提醒] {sid} 清理失败：{exc}")

    print("\n=== V0.2 RAG 流式对话端到端验收全部通过 ===")


if __name__ == "__main__":
    main()
