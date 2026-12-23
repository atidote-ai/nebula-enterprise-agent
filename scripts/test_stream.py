"""终端 SSE 流式对话验收脚本。

仅依赖 Python 标准库，向本地 FastAPI 服务的 /api/v1/chat/stream 发送提问，
并在终端中实时逐块打印模型输出的流式文本。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_stream.py
    .\\.venv\\Scripts\\python.exe scripts\\test_stream.py "请介绍一下 FastAPI 的核心优势"
"""

import json
import sys
import urllib.error
import urllib.request

# 默认请求地址与测试问题
API_URL = "http://127.0.0.1:8000/api/v1/chat/stream"
DEFAULT_MESSAGE = "请用三句话简述什么是 RAG（检索增强生成）？"


def main() -> None:
    """发起流式对话请求并实时解析打印 SSE 响应。"""
    # 确保 Windows 终端下中文输出不乱码
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    # 支持从命令行传入自定义提问，未传则使用默认问题
    message = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MESSAGE
    payload = json.dumps({"message": message}, ensure_ascii=False).encode("utf-8")

    request = urllib.request.Request(
        url=API_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        },
        method="POST",
    )

    print(f"提问：{message}")
    print("回复：", end="", flush=True)

    try:
        # 逐行读取服务端推送的 SSE 事件帧，实现终端实时逐字渲染
        with urllib.request.urlopen(request, timeout=60) as response:
            for raw_line in response:
                line = raw_line.decode("utf-8", errors="replace").strip()

                # 跳过 SSE 空行分隔符与非 data 行
                if not line or not line.startswith("data:"):
                    continue

                data_str = line[len("data:") :].strip()

                # 收到流结束标记后退出循环
                if data_str == "[DONE]":
                    print("\n\n[流式输出完成]")
                    return

                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                if "error" in event:
                    print(f"\n\n[服务端返回错误] {event['error']}")
                    sys.exit(1)

                content = event.get("content")
                if content:
                    print(content, end="", flush=True)

        print()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"\n[请求失败] HTTP {exc.code}: {body}")
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"\n[连接失败] 无法访问 {API_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
        sys.exit(1)


if __name__ == "__main__":
    main()
