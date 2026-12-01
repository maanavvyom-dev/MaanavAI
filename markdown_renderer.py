"""Render common assistant Markdown in a Tk Text widget without showing delimiters."""
import re


_INLINE = re.compile(
    r"!\[([^\]]*)\]\((https?://[^)\s]+)\)"
    r"|\[([^\]]+)\]\((https?://[^)\s]+)\)"
    r"|\*\*(.+?)\*\*|__(.+?)__"
    r"|(?<!\*)\*([^*\n]+)\*(?!\*)"
    r"|(?<!_)_([^_\n]+)_(?!_)"
    r"|`([^`\n]+)`|~~([^~\n]+)~~"
)
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_LIST = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.+)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_FENCE = re.compile(r"^\s{0,3}(```+|~~~+)(.*)$")
_RULE = re.compile(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")


def clean_assistant_text(value):
    """Return readable plain text for speech and other non-Markdown surfaces."""
    value = str(value or "")
    value = re.sub(r"(?i)</?text\s*>", "", value)
    value = re.sub(r"(?i)(?:/?text/)+text\b|#text\b", "", value)
    value = re.sub(r"(?m)^\s{0,3}(?:```|~~~)[^\n]*$", "", value)
    value = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", value)
    value = re.sub(r"(?m)^\s{0,3}>\s?", "", value)
    value = re.sub(r"(?m)^\s*[-*+]\s+", "", value)
    value = re.sub(r"(?m)^\s*\d+[.)]\s+", "", value)
    value = re.sub(r"(?m)^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$", "", value)
    value = re.sub(r"!\[([^\]]*)\]\(https?://[^)]+\)", r"\1", value)
    value = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", value)
    value = re.sub(r"\*\*(.*?)\*\*|__(.*?)__", lambda m: m.group(1) or m.group(2), value)
    value = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)|(?<!_)_([^_]+)_(?!_)", lambda m: m.group(1) or m.group(2), value)
    value = re.sub(r"`([^`]+)`|~~([^~]+)~~", lambda m: m.group(1) or m.group(2), value)
    value = re.sub(r"[ \t]+\n", "\n", value)
    return re.sub(r"\n{3,}", "\n\n", value).strip()


def _insert(widget, text, tag=None):
    if not text:
        return
    tags = ("assistant_message", tag) if tag else ("assistant_message",)
    widget.insert("end", text, tags)


def _insert_inline(widget, text):
    position = 0
    for match in _INLINE.finditer(text):
        _insert(widget, text[position:match.start()])
        groups = match.groups()
        if groups[0] is not None:
            label = groups[0] or "Image"
            _insert(widget, label, "md_link")
        elif groups[2] is not None:
            _insert(widget, groups[2], "md_link")
            _insert(widget, f" ({groups[3]})")
        elif groups[4] is not None or groups[5] is not None:
            _insert(widget, groups[4] or groups[5], "md_bold")
        elif groups[6] is not None:
            _insert(widget, groups[6], "md_italic")
        elif groups[7] is not None:
            _insert(widget, groups[7], "md_italic")
        elif groups[8] is not None:
            _insert(widget, groups[8], "md_inline_code")
        else:
            _insert(widget, groups[9], "md_strike")
        position = match.end()
    _insert(widget, text[position:])


def _is_block_start(lines, index):
    line = lines[index]
    return bool(
        _FENCE.match(line) or _HEADING.match(line) or _LIST.match(line)
        or _QUOTE.match(line) or _RULE.match(line)
        or ("|" in line and index + 1 < len(lines) and _TABLE_RULE.match(lines[index + 1]))
    )


def insert_markdown(widget, value):
    """Insert Markdown blocks and inline formatting into a Tk-compatible Text widget."""
    lines = str(value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue

        fence = _FENCE.match(line)
        if fence:
            marker = fence.group(1)
            code = []
            index += 1
            while index < len(lines):
                closing = _FENCE.match(lines[index])
                if closing and closing.group(1)[0] == marker[0]:
                    index += 1
                    break
                code.append(lines[index])
                index += 1
            _insert(widget, "\n".join(code).rstrip() + "\n\n", "md_code_block")
            continue

        heading = _HEADING.match(line)
        if heading:
            level = min(len(heading.group(1)), 3)
            start = widget.index("end-1c") if hasattr(widget, "index") else None
            _insert_inline(widget, heading.group(2))
            if start is None:
                widget.tag_add(f"md_heading{level}", "end-1l linestart", "end-1l lineend")
            else:
                widget.tag_add(f"md_heading{level}", start, widget.index("end-1c"))
            _insert(widget, "\n\n")
            index += 1
            continue

        if _RULE.match(line):
            _insert(widget, "────────────────────────\n\n", "md_rule")
            index += 1
            continue

        if "|" in line and index + 1 < len(lines) and _TABLE_RULE.match(lines[index + 1]):
            while index < len(lines) and "|" in lines[index]:
                cells = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
                if not _TABLE_RULE.match(lines[index]):
                    _insert_inline(widget, "    │    ".join(cells))
                    _insert(widget, "\n")
                index += 1
            _insert(widget, "\n")
            continue

        quote = _QUOTE.match(line)
        if quote:
            _insert(widget, "▎ ", "md_quote")
            _insert_inline(widget, quote.group(1))
            _insert(widget, "\n\n")
            index += 1
            continue

        list_item = _LIST.match(line)
        if list_item:
            indent = "  " * min(len(list_item.group(1)) // 2, 6)
            marker = list_item.group(2)
            prefix = marker + " " if marker[0].isdigit() else "• "
            _insert(widget, indent + prefix, "md_list_marker")
            _insert_inline(widget, list_item.group(3))
            _insert(widget, "\n")
            index += 1
            while index < len(lines) and _LIST.match(lines[index]):
                item = _LIST.match(lines[index])
                indent = "  " * min(len(item.group(1)) // 2, 6)
                marker = item.group(2)
                prefix = marker + " " if marker[0].isdigit() else "• "
                _insert(widget, indent + prefix, "md_list_marker")
                _insert_inline(widget, item.group(3))
                _insert(widget, "\n")
                index += 1
            _insert(widget, "\n")
            continue

        paragraph = [line.strip()]
        index += 1
        while index < len(lines) and lines[index].strip() and not _is_block_start(lines, index):
            paragraph.append(lines[index].strip())
            index += 1
        _insert_inline(widget, " ".join(paragraph))
        _insert(widget, "\n\n")
