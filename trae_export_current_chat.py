import argparse
import json
import html
import re
import time
from datetime import datetime
from pathlib import Path

import requests
import websocket


def get_targets(port: int):
    resp = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=5)
    resp.raise_for_status()
    return resp.json()


def pick_page(targets):
    pages = [t for t in targets if t.get("type") == "page"]
    for page in pages:
        if "Trae" in page.get("title", ""):
            return page
    if pages:
        return pages[0]
    raise RuntimeError("no debuggable Trae page found")


def eval_js(ws_url: str, expression: str):
    ws = websocket.create_connection(ws_url, timeout=10, suppress_origin=True)
    try:
        ws.send(
            json.dumps(
                {
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {
                        "expression": expression,
                        "returnByValue": True,
                        "awaitPromise": True,
                    },
                }
            )
        )
        while True:
            resp = json.loads(ws.recv())
            if resp.get("id") == 1:
                if "error" in resp:
                    raise RuntimeError(json.dumps(resp["error"], ensure_ascii=False))
                result = resp.get("result", {})
                if "exceptionDetails" in result:
                    raise RuntimeError(json.dumps(resp, ensure_ascii=False, indent=2))
                return result["result"].get("value")
    finally:
        ws.close()


CHAT_META_EXPR = r"""
(() => {
  const scroller = document.querySelector('.chat-content-container');
  const wrap = document.querySelector('[data-msg-count]');
  const tasks = [...document.querySelectorAll('[class*="task-item"]')]
    .map((el, idx) => ({
      idx,
      text: (el.innerText || '').trim(),
      selected: (el.className || '').toString().includes('selected'),
    }))
    .filter(item => item.text);
  return {
    title: document.title,
    expectedCount: wrap ? Number(wrap.getAttribute('data-msg-count')) : null,
    visibleTurns: document.querySelectorAll('.chat-turn').length,
    hasChatScroller: !!scroller,
    scrollHeight: scroller?.scrollHeight || 0,
    clientHeight: scroller?.clientHeight || 0,
    rawChatTextLength:
      document.querySelector('.index-module__chat-virtua-inner-width-limiter___p6BK8')?.innerText?.trim()?.length ||
      document.querySelector('.chat-content-container')?.innerText?.trim()?.length ||
      0,
    tasks,
  };
})()
"""


SCRAPE_EXPR = r"""
(() => {
  const textOf = (el) => (el?.innerText || el?.textContent || '').trim();
  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    if (el.getClientRects().length === 0) return false;
    if (!el.offsetParent && style.position !== 'fixed') return false;
    return true;
  };
  const structuredTurn = (el) => {
    const role = el.classList.contains('user')
      ? 'user'
      : el.classList.contains('assistant')
      ? 'assistant'
      : 'unknown';

    if (role === 'user') {
      return {
        kind: 'user',
        blocks: [{ type: 'user_text', text: textOf(el), visible: true }],
      };
    }

    const thoughtHeader = el.querySelector('.ai-deep-thinking-state-bar');
    const thoughtCollapsed =
      !!thoughtHeader &&
      /SmallRight/.test((thoughtHeader.querySelector('.ai-deep-thinking-state-bar__icon')?.className || '').toString());

    const tasks = [...el.querySelectorAll('.assistant-chat-turn-content .agent-plan-items > .ai-agent-task')]
      .map((task) => {
        const markdown = task.querySelector('.chat-markdown');
        const reasoningTitle = textOf(task.querySelector('.icb-plan-reasoning-content__title_text'));
        const commandCard = task.querySelector('.icd-run-command-card-v2');
        const fileCard = task.querySelector('.icd-file-card-wrapper');
        const fileView = task.querySelector('.icd-file-view');
        const visible = isVisible(task);

        if (markdown) {
          return {
            type: 'markdown',
            title: reasoningTitle,
            text: textOf(markdown),
            visible,
          };
        }
        if (commandCard) {
          return {
            type: 'command',
            title: reasoningTitle,
            cwd: textOf(commandCard.querySelector('.icd-run-command-card-v2-dir-text')),
            mode: textOf(commandCard.querySelector('.ai-runCommandCard-historyRunMode')),
            command: textOf(commandCard.querySelector('.icd-run-command-card-v2-command-text')),
            output:
              textOf(commandCard.querySelector('.icd-run-command-card-v2-command-output .terminal-mirror-history')) ||
              textOf(commandCard.querySelector('.icd-run-command-card-v2-command-output')),
            visible,
          };
        }
        if (fileCard) {
          return {
            type: 'file_change',
            title: reasoningTitle,
            text: textOf(fileCard),
            visible,
          };
        }
        if (fileView) {
          return {
            type: 'file_ref',
            title: reasoningTitle,
            text: textOf(fileView),
            visible,
          };
        }
        return {
          type: 'text',
          title: reasoningTitle,
          text: textOf(task),
          visible,
        };
      })
      .filter((item) => item.text || item.command || item.output || item.cwd);

    return {
      kind: 'assistant',
      hasReasoningBar: !!el.querySelector('.ai-deep-thinking-state-bar'),
      thoughtCollapsed,
      blocks: tasks.map((item) => ({
        ...item,
        section: item.visible ? 'visible' : 'thought',
      })),
    };
  };

  const turns = [...document.querySelectorAll('.chat-turn')]
    .map((el, idx) => ({
      idx,
      messageId: el.getAttribute('data-message-id') || '',
      role: el.classList.contains('user')
        ? 'user'
        : el.classList.contains('assistant')
        ? 'assistant'
        : 'unknown',
      turnIndex: Number(el.getAttribute('data-turn-index') || 0),
      text: (el.innerText || '').trim(),
      structured: structuredTurn(el),
    }))
    .filter(item => item.text);

  const scroller = document.querySelector('.chat-content-container');
  const wrap = document.querySelector('[data-msg-count]');

  return {
    title: document.title,
    expectedCount: wrap ? Number(wrap.getAttribute('data-msg-count')) : null,
    turnCount: turns.length,
    turns,
    scrollState: scroller
      ? {
          scrollTop: scroller.scrollTop,
          scrollHeight: scroller.scrollHeight,
          clientHeight: scroller.clientHeight,
        }
      : null,
  };
})()
"""


def wait_for_chat(ws_url: str, timeout_s: int, stable_polls: int):
    deadline = time.time() + timeout_s
    stable_hits = 0
    last_signature = None
    last_task_signature = None

    while time.time() < deadline:
        meta = eval_js(ws_url, CHAT_META_EXPR)
        expected = meta.get("expectedCount")
        visible = meta.get("visibleTurns", 0)
        ready = bool(expected and expected > 0) or visible > 0
        tasks = meta.get("tasks") or []
        task_signature = tuple((item.get("text", ""), bool(item.get("selected"))) for item in tasks[:10])

        if task_signature != last_task_signature:
            print("")
            print("[Trae] Current detectable task list:")
            if tasks:
                for item in tasks[:10]:
                    prefix = "* " if item.get("selected") else "  "
                    print(f"{prefix}{item.get('text', '').replace(chr(10), ' ')[:120]}")
            else:
                print("  (no task titles detected yet)")
            print("[Trae] Please click the target conversation, then wait.")
            last_task_signature = task_signature

        selected = next((item for item in tasks if item.get("selected")), None)
        selected_name = (selected or {}).get("text", "").replace("\n", " ")[:120] if selected else "(none)"
        print(
            f"[Trae] Detected session: {selected_name} | visible turns: {visible} | expected: {expected or 0} | raw chars: {meta.get('rawChatTextLength', 0)}"
        )

        if ready:
            signature = (expected, visible, meta.get("scrollHeight", 0))
            if signature == last_signature:
                stable_hits += 1
            else:
                stable_hits = 1
                last_signature = signature

            if stable_hits >= stable_polls:
                print("[Trae] Chat content looks stable. Starting export scan...")
                return meta
        else:
            stable_hits = 0
            last_signature = None

        time.sleep(2)

    raise TimeoutError("等待聊天页超时。Trae 可能还停留在欢迎页或非目标会话。")


def sanitize_filename(name: str) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip())
    name = re.sub(r'[<>:"/\\|?*]', "_", name)
    name = name.strip(" ._")
    return name[:80] or "trae_chat"


def pick_session_name(meta: dict, data: dict) -> str:
    tasks = meta.get("tasks") or []
    selected = next((item for item in tasks if item.get("selected")), None)
    if selected and selected.get("text"):
        text = selected["text"].replace("\n", " ").strip()
        return sanitize_filename(text)
    title = data.get("title", "")
    title = title.replace(" - Trae", "").strip()
    return sanitize_filename(title)


def split_blocks(text: str):
    parts = re.split(r"\n\s*\n", text.strip())
    return [part.strip() for part in parts if part.strip()]


def looks_like_trace_block(block: str) -> bool:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if not lines:
        return False
    joined = "\n".join(lines)
    if any(
        marker in joined
        for marker in [
            "在沙箱中",
            "在终端查看",
            "查看变更",
            "Thought",
            "result\\",
            "catalog\\",
            "Ancoj\\",
            "$",
            "ls ",
            "head -n",
            "Processing ",
            "[5 rows x",
        ]
    ):
        return True
    if all(
        re.search(r"[\\/$><:=]|\.py|\.csv|\.json|\.md|\[\d+ rows", line)
        or len(line) < 20
        for line in lines
    ):
        return True
    return False


def looks_like_answer_block(block: str) -> bool:
    compact = block.replace("\n", " ").strip()
    if len(compact) < 20:
        return False
    if any(token in compact for token in ["我已经", "是的", "不是", "可以", "结论", "建议", "总结", "路线", "验证结果", "本次主要改动"]):
        return True
    cjk = sum(1 for ch in compact if "\u4e00" <= ch <= "\u9fff")
    punct = sum(compact.count(ch) for ch in "，。；：？！")
    return cjk >= 16 and punct >= 2


def parse_assistant_message(raw: str):
    text = raw.strip()
    if text.startswith("Builder\n"):
        text = text[len("Builder\n") :].lstrip()
    elif text == "Builder":
        text = ""

    if "思考过程" not in text:
        return {"main": text.strip(), "thought": ""}

    before, after = text.split("思考过程", 1)
    preface = before.strip()
    blocks = split_blocks(after)
    if not blocks:
        return {"main": preface, "thought": ""}

    answer_start = None
    for idx in range(len(blocks) - 1, -1, -1):
        if looks_like_answer_block(blocks[idx]) and not looks_like_trace_block(blocks[idx]):
            answer_start = idx
            break

    if answer_start is None:
        return {"main": (preface + "\n\n" + after.strip()).strip(), "thought": ""}

    thought_blocks = blocks[:answer_start]
    answer_blocks = blocks[answer_start:]
    thought = "\n\n".join(block for block in thought_blocks if block.strip()).strip()
    main = "\n\n".join(block for block in answer_blocks if block.strip()).strip()

    if preface:
        main = (preface + "\n\n" + main).strip()

    return {"main": main, "thought": thought}


def strip_user_metadata(text: str) -> str:
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return ""

    def is_time_line(line: str) -> bool:
        s = line.strip()
        return bool(
            re.match(r"^(昨天|今天|\d+月\d+日)\s+\d{1,2}:\d{2}$", s)
            or re.match(r"^\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}$", s)
        )

    if lines and is_time_line(lines[0]):
        lines.pop(0)
    if lines and re.match(r"^[A-Za-z0-9_@.-]{3,}$", lines[0].strip()):
        lines.pop(0)
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).strip()


def assistant_blocks(turn: dict):
    structured = turn.get("structured") or {}
    blocks = structured.get("blocks")
    return blocks if isinstance(blocks, list) else []


def block_text(block: dict) -> str:
    if block.get("type") == "command":
        parts = [block.get("title") or "", block.get("cwd") or "", block.get("mode") or "", block.get("command") or "", block.get("output") or ""]
        return "\n".join(part for part in parts if part).strip()
    return (block.get("text") or "").strip()


def assistant_visible_blocks(turn: dict):
    blocks = assistant_blocks(turn)
    visible = [block for block in blocks if block.get("visible")]
    if visible:
        return visible

    structured = turn.get("structured") or {}
    if structured.get("thoughtCollapsed"):
        return []

    parsed = parse_assistant_message(turn.get("text", ""))
    main = parsed.get("main", "").strip()
    return [{"type": "markdown", "text": main, "visible": True, "section": "visible"}] if main else []


def assistant_hidden_blocks(turn: dict):
    blocks = assistant_blocks(turn)
    hidden = [block for block in blocks if not block.get("visible")]
    if hidden:
        return hidden
    return []


def assistant_main_blocks(turn: dict):
    visible = assistant_visible_blocks(turn)
    markdown_blocks = [block for block in visible if block.get("type") == "markdown" and block_text(block)]
    if markdown_blocks:
        return markdown_blocks
    text_blocks = [block for block in visible if block.get("type") == "text" and block_text(block)]
    return text_blocks


def assistant_aux_blocks(turn: dict):
    structured = turn.get("structured") or {}
    if not structured.get("hasReasoningBar"):
        return []
    visible = assistant_visible_blocks(turn)
    aux = [block for block in visible if block.get("type") not in {"markdown", "text"}]
    aux.extend(assistant_hidden_blocks(turn))
    return aux


def visible_assistant_main(turn: dict) -> str:
    chunks = []
    for block in assistant_main_blocks(turn):
        if block.get("type") in {"markdown", "text"}:
            text = block_text(block)
            if text:
                chunks.append(text)
    if chunks:
        return "\n\n".join(chunks).strip()
    return parse_assistant_message(turn.get("text", "")).get("main", "").strip()


def assistant_thought_items(turn: dict):
    return assistant_aux_blocks(turn)


def core_message(turn: dict) -> dict:
    text = (turn.get("text") or "").strip()
    if turn.get("role") == "assistant":
        main = visible_assistant_main(turn)
        if main:
            thought_items = assistant_thought_items(turn)
            thought_text = "\n\n".join(
                block_text(item) for item in thought_items if block_text(item)
            ).strip()
            return {"main": main, "thought": thought_text}
        parsed = parse_assistant_message(text)
        return {"main": parsed["main"], "thought": parsed["thought"]}
    return {"main": strip_user_metadata(text), "thought": ""}


def warmup_history(ws_url: str):
    print("[Warmup] Starting aggressive history warmup...")
    last_expected = None
    last_visible = None
    stable_rounds = 0

    for round_index in range(1, 7):
        bottom = eval_js(
            ws_url,
            r"""
(() => {
  const el = document.querySelector('.chat-content-container');
  if (!el) return null;
  el.scrollTop = el.scrollHeight;
  return { scrollTop: el.scrollTop, max: Math.max(0, el.scrollHeight - el.clientHeight) };
})()
""",
        )
        time.sleep(0.6)

        top = eval_js(
            ws_url,
            r"""
(() => {
  const el = document.querySelector('.chat-content-container');
  if (!el) return null;
  el.scrollTop = 0;
  return { scrollTop: el.scrollTop, max: Math.max(0, el.scrollHeight - el.clientHeight) };
})()
""",
        )
        time.sleep(1.4)

        meta = eval_js(ws_url, CHAT_META_EXPR)
        expected = meta.get("expectedCount") or 0
        visible = meta.get("visibleTurns") or 0
        raw_chars = meta.get("rawChatTextLength") or 0
        print(
            f"[Warmup] round={round_index} visible={visible} expected={expected} raw={raw_chars} bottom={int((bottom or {}).get('scrollTop', 0))} top={int((top or {}).get('scrollTop', 0))}"
        )

        if expected == last_expected and visible == last_visible:
            stable_rounds += 1
        else:
            stable_rounds = 0
            last_expected = expected
            last_visible = visible

        if stable_rounds >= 2:
            break

    print("[Warmup] Finished.")


def collect_all_turns(ws_url: str):
    meta = eval_js(ws_url, CHAT_META_EXPR)
    if not meta or not meta.get("hasChatScroller"):
        raise RuntimeError("chat container not found")

    seen = {}
    pos = 0
    stagnate = 0
    last_unique = 0
    passes = 0
    max_passes = 5
    scan_round = 1

    while True:
        state = eval_js(
            ws_url,
            f"""
(() => {{
  const el = document.querySelector('.chat-content-container');
  if (!el) return null;
  const max = Math.max(0, el.scrollHeight - el.clientHeight);
  el.scrollTop = {int(pos)};
  return {{
    scrollTop: el.scrollTop,
    max,
    clientHeight: el.clientHeight,
    scrollHeight: el.scrollHeight,
  }};
}})()
""",
        )
        if not state:
            break

        time.sleep(0.08)
        snap = eval_js(ws_url, SCRAPE_EXPR)

        for turn in snap["turns"]:
            message_id = turn.get("messageId") or f"turn-{turn.get('turnIndex', 0)}-{turn['idx']}"
            seen.setdefault(message_id, turn)

        if len(seen) == last_unique:
            stagnate += 1
        else:
            stagnate = 0
            last_unique = len(seen)

        expected = snap.get("expectedCount")
        print(
            f"[Scan] round={scan_round} scroll={int(state['scrollTop'])}/{int(state['max'])} visible={snap['turnCount']} unique={len(seen)} expected={expected or 0}"
        )
        if expected and len(seen) >= expected:
            break

        if state["scrollTop"] >= state["max"]:
            passes += 1
            scan_round += 1
            print(f"[Scan] Reached bottom. Restarting from top for another pass ({passes}/{max_passes})...")
            if passes >= max_passes or stagnate >= 5:
                break
            pos = 0
            continue

        step = max(80, int(state["clientHeight"] * 0.35))
        pos = min(state["max"], state["scrollTop"] + step)

    turns = list(seen.values())
    turns.sort(key=lambda item: (item.get("turnIndex", 0), item.get("messageId", "")))
    print(f"[Scan] Finished. Captured {len(turns)} unique messages.")
    return {
        "title": meta["title"],
        "expectedCount": meta.get("expectedCount"),
        "turnCount": len(turns),
        "exportedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "turns": turns,
    }


def to_markdown(data):
    lines = [f"# {data['title']}", ""]
    lines.append(f"Exported at: {data['exportedAt']}")
    if data.get("expectedCount") is not None:
        lines.append(f"Expected messages: {data['expectedCount']}")
    lines.append(f"Captured messages: {data['turnCount']}")
    summary = data.get("summary") or {}
    if summary:
        lines.append(f"First turn index: {summary.get('firstTurnIndex')}")
        lines.append(f"Last turn index: {summary.get('lastTurnIndex')}")
        lines.append(f"Suspect missing head: {summary.get('suspectMissingHead')}")
    lines.append("")

    for turn in data["turns"]:
        role = turn["role"].upper()
        turn_index = turn.get("turnIndex")
        heading = f"## {role}"
        if turn_index:
            heading += f" #{turn_index}"
        lines.append(heading)
        lines.append("")
        if turn["role"] == "assistant":
            lines.append(visible_assistant_main(turn))
        else:
            lines.append(strip_user_metadata(turn.get("text", "")))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_visible_block_html(block: dict) -> str:
    block_type = block.get("type")
    if block_type == "command":
        return render_thought_item_html(block)
    if block_type in {"file_ref", "file_change"}:
        return render_thought_item_html(block)
    text = html.escape(block_text(block)).replace("\n", "<br>\n")
    if not text:
        return ""
    cls = "message-block markdown-block" if block_type == "markdown" else "message-block text-block"
    return f'<div class="{cls}">{text}</div>'


def render_thought_item_html(item: dict) -> str:
    item_type = item.get("type")
    title = html.escape(item.get("title") or "")

    if item_type == "command":
        cwd = html.escape(item.get("cwd") or "")
        mode = html.escape(item.get("mode") or "")
        command = html.escape(item.get("command") or "").replace("\n", "<br>\n")
        output = html.escape(item.get("output") or "").replace("\n", "<br>\n")
        return (
            '<div class="thought-card command-card">'
            f'<div class="thought-card-top"><span class="thought-kind">命令</span><span class="thought-cwd">{cwd}</span><span class="thought-mode">{mode}</span></div>'
            f'<div class="thought-command">{command}</div>'
            f'<details class="thought-output"><summary>查看输出</summary><div class="thought-output-body">{output}</div></details>'
            "</div>"
        )

    if item_type == "file_change":
        text = html.escape(item.get("text") or "").replace("\n", "<br>\n")
        return (
            '<div class="thought-card file-card">'
            f'<div class="thought-card-top"><span class="thought-kind">变更</span><span class="thought-title">{title}</span></div>'
            f'<div class="thought-body">{text}</div>'
            "</div>"
        )

    if item_type == "file_ref":
        text = html.escape(item.get("text") or "").replace("\n", "<br>\n")
        return (
            '<div class="thought-card file-card">'
            f'<div class="thought-card-top"><span class="thought-kind">文件</span><span class="thought-title">{title}</span></div>'
            f'<div class="thought-body">{text}</div>'
            "</div>"
        )

    text = html.escape(item.get("text") or "").replace("\n", "<br>\n")
    if not text:
        return ""
    return (
        '<div class="thought-card text-card">'
        f'<div class="thought-card-top"><span class="thought-kind">{html.escape(title or "Thought")}</span></div>'
        f'<div class="thought-body">{text}</div>'
        "</div>"
    )


def to_html(data):
    summary = data.get("summary") or {}
    session_name = html.escape(data.get("sessionName", data["title"]))
    title = html.escape(data["title"])
    exported_at = html.escape(data["exportedAt"])
    expected = data.get("expectedCount")
    turns = data["turns"]

    cards = []
    for turn in turns:
        role = turn["role"]
        role_label = "USER" if role == "user" else "ASSISTANT"
        turn_index = turn.get("turnIndex")
        heading = f"{role_label}"
        if turn_index:
            heading += f" #{turn_index}"

        parsed = core_message(turn)
        thought_items = assistant_thought_items(turn)

        chip_label = "You" if role == "user" else "Builder"
        chip_html = (
            '<div class="bubble-head">'
            f'<span class="speaker-chip">{html.escape(chip_label)}</span>'
            f'<span class="turn-chip">{html.escape(heading)}</span>'
            '</div>'
        )

        if role == "assistant":
            primary_blocks = assistant_main_blocks(turn)
            visible_html = "".join(render_visible_block_html(block) for block in primary_blocks) or (
                f'<div class="message-body">{html.escape(parsed["main"]).replace("\n", "<br>\n")}</div>'
                if parsed["main"]
                else ""
            )
            main_section = chip_html + visible_html
        else:
            user_text = strip_user_metadata(turn.get("text", ""))
            is_long = len(user_text) > 1400 or user_text.count("\n") > 30
            main_html = html.escape(user_text).replace("\n", "<br>\n")
            main_section = (
                chip_html +
                '<details class="message-details" open>'
                '<summary>展开全文</summary>'
                f'<div class="message-body">{main_html}</div>'
                "</details>"
                if is_long
                else chip_html + f'<div class="message-body">{main_html}</div>'
            )

        thought_section = ""
        if role == "assistant" and thought_items:
            thought_cards = "".join(render_thought_item_html(item) for item in thought_items)
            structured = turn.get("structured") or {}
            open_attr = "" if structured.get("thoughtCollapsed", True) else " open"
            if thought_cards.strip():
                thought_section = (
                    f'<details class="thought-block"{open_attr}>'
                    '<summary>思考过程</summary>'
                    f'<div class="thought-stack">{thought_cards}</div>'
                    "</details>"
                )

        content = main_section + thought_section

        cards.append(
            f'<section class="message-row {role}">'
            f'<div class="bubble">{content}</div>'
            f"</section>"
        )

    expected_line = f"<div><strong>Expected:</strong> {expected}</div>" if expected is not None else ""
    first_line = f"<div><strong>First turn:</strong> {summary.get('firstTurnIndex')}</div>"
    last_line = f"<div><strong>Last turn:</strong> {summary.get('lastTurnIndex')}</div>"
    miss_line = f"<div><strong>Suspect missing head:</strong> {summary.get('suspectMissingHead')}</div>"

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{session_name}</title>
  <style>
    :root {{
      --bg: #f6f7fb;
      --sidebar-glow: rgba(92, 114, 255, 0.08);
      --panel: rgba(255,255,255,0.88);
      --panel-strong: #ffffff;
      --text: #1f2937;
      --muted: #667085;
      --muted-2: #98a2b3;
      --user: #e8f3ff;
      --assistant: #ffffff;
      --thought: #f7f8fa;
      --border: rgba(16,24,40,0.10);
      --border-strong: rgba(16,24,40,0.14);
      --shadow: 0 8px 30px rgba(15, 23, 42, 0.07);
      --radius: 18px;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font: 15px/1.65 "Microsoft YaHei UI", "PingFang SC", sans-serif;
      color: var(--text);
      background:
        radial-gradient(circle at top left, var(--sidebar-glow), transparent 26%),
        linear-gradient(180deg, #fbfcfe 0%, var(--bg) 100%);
    }}
    .wrap {{
      max-width: 980px;
      margin: 0 auto;
      padding: 20px 18px 72px;
    }}
    .topbar {{
      position: sticky;
      top: 0;
      z-index: 3;
      backdrop-filter: blur(10px);
      background: rgba(246, 247, 251, 0.72);
      padding: 8px 0 14px;
      margin-bottom: 6px;
    }}
    .hero {{
      background: var(--panel);
      border: 1px solid var(--border-strong);
      border-radius: 16px;
      box-shadow: var(--shadow);
      padding: 14px 16px;
    }}
    .hero h1 {{
      margin: 0 0 4px;
      font-size: 18px;
      line-height: 1.35;
      font-weight: 700;
    }}
    .sub {{
      color: var(--muted);
      margin-bottom: 10px;
      font-size: 13px;
    }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
      gap: 8px;
      font-size: 12px;
    }}
    .stats > div {{
      background: rgba(255,255,255,0.84);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 8px 10px;
    }}
    .chat {{
      display: flex;
      flex-direction: column;
      gap: 12px;
      padding-top: 6px;
    }}
    .message-row {{
      display: flex;
    }}
    .message-row.user {{
      justify-content: flex-end;
    }}
    .message-row.assistant {{
      justify-content: flex-start;
    }}
    .bubble {{
      width: min(74ch, 92%);
      border-radius: var(--radius);
      border: 1px solid var(--border);
      box-shadow: var(--shadow);
      padding: 12px 14px;
      background: var(--assistant);
      position: relative;
    }}
    .message-row.user .bubble {{
      background: var(--user);
      border-top-right-radius: 8px;
    }}
    .message-row.assistant .bubble {{
      border-top-left-radius: 8px;
      background: linear-gradient(180deg, #ffffff 0%, #fbfcff 100%);
    }}
    .bubble-head {{
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 8px;
      flex-wrap: wrap;
    }}
    .speaker-chip, .turn-chip {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 11px;
      font-weight: 700;
      border-radius: 999px;
      padding: 3px 8px;
    }}
    .speaker-chip {{
      color: #344054;
      background: #eef2ff;
      border: 1px solid #dbe4ff;
    }}
    .turn-chip {{
      color: var(--muted-2);
      background: #f8fafc;
      border: 1px solid #e5e7eb;
    }}
    .message-body {{
      white-space: normal;
      word-break: break-word;
    }}
    .message-block {{
      margin-top: 8px;
      white-space: normal;
      word-break: break-word;
    }}
    .message-block:first-of-type {{
      margin-top: 0;
    }}
    .markdown-block {{
      color: var(--text);
    }}
    .text-block {{
      color: #475467;
    }}
    details {{
      display: block;
    }}
    summary {{
      cursor: pointer;
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
      margin-bottom: 10px;
      user-select: none;
      list-style: none;
    }}
    summary::-webkit-details-marker {{ display: none; }}
    .message-details > summary::before,
    .thought-block > summary::before {{
      content: "▸";
      display: inline-block;
      margin-right: 6px;
      transition: transform .18s ease;
    }}
    .message-details[open] > summary::before,
    .thought-block[open] > summary::before {{
      transform: rotate(90deg);
    }}
    .thought-block {{
      margin-top: 10px;
      background: var(--thought);
      border: 1px dashed var(--border-strong);
      border-radius: 12px;
      padding: 10px 12px;
    }}
    .thought-block > summary {{
      margin-bottom: 0;
    }}
    .thought-stack {{
      margin-top: 10px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .thought-card {{
      background: #fff;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 10px 12px;
    }}
    .thought-card-top {{
      display: flex;
      gap: 8px;
      align-items: center;
      flex-wrap: wrap;
      margin-bottom: 8px;
      font-size: 12px;
      color: var(--muted);
    }}
    .thought-kind {{
      background: #eef2ff;
      color: #344054;
      border: 1px solid #dbe4ff;
      border-radius: 999px;
      padding: 2px 8px;
      font-weight: 700;
    }}
    .thought-title, .thought-cwd, .thought-mode {{
      color: var(--muted);
    }}
    .thought-command, .thought-body, .thought-output-body {{
      margin-top: 10px;
      color: #475467;
      font-size: 14px;
      white-space: normal;
      word-break: break-word;
    }}
    .thought-command, .thought-output-body {{
      font-family: Consolas, "Courier New", monospace;
      font-size: 13px;
      background: #fbfbfc;
      border: 1px solid #eceef2;
      border-radius: 8px;
      padding: 8px 10px;
    }}
    .thought-output {{
      margin-top: 8px;
    }}
    .message-row.user .speaker-chip {{
      color: #155b75;
      background: #f0fbff;
      border-color: #c8efff;
    }}
    @media (max-width: 700px) {{
      .wrap {{ padding: 16px 10px 56px; }}
      .hero h1 {{ font-size: 16px; }}
      .bubble {{ width: 100%; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="topbar">
      <section class="hero">
        <h1>{session_name}</h1>
        <div class="sub">{title}</div>
        <div class="stats">
          <div><strong>Exported:</strong> {exported_at}</div>
          <div><strong>Captured:</strong> {data['turnCount']}</div>
          {expected_line}
          {first_line}
          {last_line}
          {miss_line}
        </div>
      </section>
    </div>
    <main class="chat">
      {''.join(cards)}
    </main>
  </div>
</body>
</html>
"""


def json_safe_data(data: dict) -> dict:
    safe = dict(data)
    safe_turns = []
    for turn in data.get("turns", []):
      copied = dict(turn)
      copied.pop("structured", None)
      safe_turns.append(copied)
    safe["turns"] = safe_turns
    return safe


def main():
    parser = argparse.ArgumentParser(description="Export the currently loaded Trae chat")
    parser.add_argument("--port", type=int, default=9223, help="Remote debugging port")
    parser.add_argument("--wait-timeout", type=int, default=300, help="Wait timeout in seconds")
    parser.add_argument("--stable-polls", type=int, default=3, help="Stable ready polls before export")
    parser.add_argument("--output-dir", default=str(Path(__file__).resolve().parent / "exports"))
    args = parser.parse_args()

    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    page = pick_page(get_targets(args.port))
    ws_url = page["webSocketDebuggerUrl"]

    ready_meta = wait_for_chat(ws_url, timeout_s=args.wait_timeout, stable_polls=args.stable_polls)
    warmup_history(ws_url)
    data = collect_all_turns(ws_url)
    data["sessionName"] = pick_session_name(ready_meta, data)

    first_turn = data["turns"][0] if data["turns"] else {}
    last_turn = data["turns"][-1] if data["turns"] else {}
    data["summary"] = {
        "firstTurnIndex": first_turn.get("turnIndex"),
        "lastTurnIndex": last_turn.get("turnIndex"),
        "suspectMissingHead": bool(first_turn.get("turnIndex") and first_turn.get("turnIndex") > 1),
    }

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = output_dir / f"{data['sessionName']}_{timestamp}"
    md_path = base.with_suffix(".md")
    json_path = base.with_suffix(".json")
    html_path = base.with_suffix(".html")

    md_path.write_text(to_markdown(data), encoding="utf-8")
    json_path.write_text(json.dumps(json_safe_data(data), ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(to_html(data), encoding="utf-8")

    print(f"page: {page['title']}")
    print(f"session_name: {data['sessionName']}")
    print(f"expected: {data.get('expectedCount')}")
    print(f"turns: {data['turnCount']}")
    print(f"first_turn_index: {data['summary']['firstTurnIndex']}")
    print(f"last_turn_index: {data['summary']['lastTurnIndex']}")
    print(f"suspect_missing_head: {data['summary']['suspectMissingHead']}")
    print(f"markdown: {md_path}")
    print(f"html: {html_path}")
    print(f"json: {json_path}")


if __name__ == "__main__":
    main()
