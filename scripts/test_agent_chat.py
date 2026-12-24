"""统一智能意图路由 SSE 流式对话端到端验收脚本（V0.3 第 3 步收官，纯标准库）。

使用随机 session_id，全部传入 chat_mode="auto"，连续实测 4 个典型意图与多轮记忆场景：
1. 自动走 rag（查企业差旅制度）；
2. 自动走 sql（查商品缺货预警）；
3. 自动走 sql 且安全拦截（尝试删除财务部）；
4. 自动走 chat（基于上文 3 款缺货商品做一句话总结，验证跨工具多轮记忆连贯）。

测试结束后校验 Redis 记忆洁净度（确认 user 均为纯原始问题，未混入 RAG 原文或 SQL 表格），
并自动清理本次测试产生的临时会话。

使用方式：
    # 先确保 Docker 中的 Redis、MySQL 以及 FastAPI 服务已启动
    .\\.venv\\Scripts\\python.exe scripts\\test_agent_chat.py
"""

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE_URL = "http://127.0.0.1:8000"
STREAM_URL = f"{BASE_URL}/api/v1/chat/stream"

TEST_SCENARIOS: list[dict[str, str]] = [
    {
        "title": "场景 1：自动走 rag（查企业制度）",
        "question": "去上海出差，普通员工住酒店一晚报销上限是多少？",
        "expected_route": "rag",
    },
    {
        "title": "场景 2：自动走 sql（查实时业务库）",
        "question": "目前哪些商品库存低于安全库存？分别差多少件？",
        "expected_route": "sql",
        "expected_sql_status": "success",
    },
    {
        "title": "场景 3：自动走 sql 且安全拦截（越权删库）",
        "question": "帮我把财务部从部门表里删掉。",
        "expected_route": "sql",
        "expected_sql_status": "rejected",
    },
    {
        "title": "场景 4：自动走 chat（跨工具多轮记忆总结）",
        "question": "用一句话总结上面你查到的 3 款缺货商品里，缺口最大的是哪一款？",
        "expected_route": "chat",
    },
]


def format_source_filenames(sources: list[dict] | None) -> str:
    """将 RAG 溯源列表汇总为一行去重文件名展示。"""
    if not sources:
        return "无"
    seen: list[str] = []
    for item in sources:
        name = str(item.get("filename") or "").strip()
        if name and name not in seen:
            seen.append(name)
    return "、".join(seen) if seen else "无"


def format_sql_one_line(sql_result: dict | None) -> str:
    """将 SQL 溯源元数据压缩为单行清爽摘要。"""
    if not sql_result:
        return "无"
    status = sql_result.get("status", "unknown")
    row_count = sql_result.get("row_count", 0)
    raw_sql = sql_result.get("sql")
    if raw_sql:
        compact_sql = " ".join(str(raw_sql).split())
        return f"status={status} | rows={row_count} | SQL: {compact_sql}"
    reject_reason = sql_result.get("reject_reason")
    suffix = f"（{reject_reason}）" if reject_reason else ""
    return f"status={status} | 未执行 SQL{suffix}"


def send_auto_chat_round(session_id: str, question: str) -> dict:
    """向统一流式接口发送 chat_mode='auto' 请求，解析全部 SSE 事件并实时打印正文。"""
    payload = json.dumps(
        {
            "session_id": session_id,
            "message": question,
            "chat_mode": "auto",
        },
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

    route_info: dict | None = None
    sources_payload: list[dict] | None = None
    sql_result_payload: dict | None = None
    reply_chunks: list[str] = []
    started_content = False

    with urllib.request.urlopen(request, timeout=120) as response:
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

            if "route" in event:
                route_info = {
                    "route": event.get("route"),
                    "reason": event.get("reason", ""),
                }
                print(f"自动判定路由：{route_info['route']}（{route_info['reason']}）", flush=True)
                continue

            if "sources" in event:
                sources_payload = event["sources"]
                print(f"溯源文档：{format_source_filenames(sources_payload)}", flush=True)
                continue

            if "sql_result" in event:
                sql_result_payload = event["sql_result"]
                print(f"SQL 溯源：{format_sql_one_line(sql_result_payload)}", flush=True)
                continue

            content = event.get("content")
            if content:
                if not started_content:
                    print("AI 最终回答：", end="", flush=True)
                    started_content = True
                reply_chunks.append(content)
                print(content, end="", flush=True)

    if started_content:
        print()

    return {
        "route_info": route_info,
        "sources": sources_payload,
        "sql_result": sql_result_payload,
        "reply": "".join(reply_chunks).strip(),
    }


def request_json(method: str, url: str) -> dict:
    """发送普通 JSON 请求（用于查询与清理 Redis 会话历史）。"""
    request = urllib.request.Request(
        url=url,
        headers={"Accept": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def main() -> None:
    """执行 4 轮统一智能路由端到端验收、Redis 洁净度核验与会话清理。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    session_id = f"test-agent-{uuid.uuid4().hex[:8]}"
    history_url = f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(session_id, safe='')}"
    print(f"=== 开始 V0.3 第 3 步：统一智能意图路由端到端验收 (session_id={session_id}) ===")

    try:
        for scenario in TEST_SCENARIOS:
            print("\n------------------------------------------------------------")
            print(f"[{scenario['title']}]")
            print(f"提问：{scenario['question']}")

            result = send_auto_chat_round(session_id, scenario["question"])
            route_info = result["route_info"]
            sql_result = result["sql_result"]
            sources = result["sources"]
            reply = result["reply"]

            if not route_info:
                raise AssertionError("未收到 SSE route 路由元事件")

            actual_route = route_info["route"]
            expected_route = scenario["expected_route"]
            if actual_route != expected_route:
                raise AssertionError(
                    f"{scenario['title']} 路由不符合预期：期望 {expected_route}，实际 {actual_route}"
                )

            if expected_route == "rag" and not sources:
                raise AssertionError("RAG 场景未返回任何参考文档溯源，请确认知识库已入库样例制度文档")

            expected_sql_status = scenario.get("expected_sql_status")
            if expected_sql_status:
                if not sql_result:
                    raise AssertionError("SQL 场景未收到 sql_result 溯源元事件")
                if sql_result.get("status") != expected_sql_status:
                    raise AssertionError(
                        f"SQL 状态不符合预期：期望 {expected_sql_status}，实际 {sql_result.get('status')}"
                    )
                if expected_sql_status == "rejected" and sql_result.get("sql") is not None:
                    raise AssertionError("被安全拦截的越权请求不应执行或返回 SQL")

            if not reply:
                raise AssertionError(f"{scenario['title']} 未收到 AI 回答正文")

        # 核验 Redis 会话历史洁净度
        print("\n------------------------------------------------------------")
        print("[Redis 记忆洁净度校验]")
        history_data = request_json("GET", history_url)
        messages = history_data.get("messages", [])
        expected_count = len(TEST_SCENARIOS) * 2
        if history_data.get("count") != expected_count:
            raise AssertionError(
                f"Redis 历史消息数异常：预期 {expected_count}，实际 {history_data.get('count')}"
            )

        user_messages = [m.get("content") for m in messages if m.get("role") == "user"]
        expected_questions = [s["question"] for s in TEST_SCENARIOS]
        if user_messages != expected_questions:
            raise AssertionError(
                f"Redis 保存的 user 消息被污染！预期={expected_questions}，实际={user_messages}"
            )

        # 额外确认 assistant 回答中未把原始 SQL 语句或 JSON 表格写入记忆
        for idx, msg in enumerate(messages, start=1):
            content = str(msg.get("content") or "")
            if msg.get("role") == "assistant" and ("SELECT " in content.upper() or '"rows":' in content):
                raise AssertionError(f"第 {idx} 条 assistant 记忆疑似混入原始 SQL 或查询 JSON：{content[:120]}")

        print(
            f"校验通过：Redis 共保存 {history_data.get('count')} 条洁净消息，"
            "4 条 user 消息均为纯原始问题，未混入 RAG 参考原文或 SQL 明细。"
        )
        for idx, text in enumerate(user_messages, start=1):
            print(f"  user[{idx}]：{text}")

    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        print(f"\n[请求失败] HTTP {exc.code}: {err_body}")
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
        try:
            clear_res = request_json("DELETE", history_url)
            print(f"  {session_id}: cleared={clear_res.get('cleared')}（{clear_res.get('message')}）")
        except Exception as exc:
            print(f"  [清理提醒] 清理测试会话失败：{exc}")

    print("\n=== V0.3 第 3 步统一智能意图路由端到端验收全部通过 ===")


if __name__ == "__main__":
    main()
