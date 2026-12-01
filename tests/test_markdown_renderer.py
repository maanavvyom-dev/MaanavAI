import unittest

from markdown_renderer import clean_assistant_text, insert_markdown


class RecordingText:
    def __init__(self):
        self.parts = []
        self.tags = []

    def insert(self, _index, text, tags=()):
        self.parts.append(text)
        self.tags.extend(tags if isinstance(tags, tuple) else (tags,))

    def tag_add(self, tag, *_args):
        self.tags.append(tag)

    @property
    def text(self):
        return "".join(self.parts)


class MarkdownRendererTests(unittest.TestCase):
    def test_renders_common_blocks_and_inline_styles_without_markers(self):
        widget = RecordingText()
        insert_markdown(
            widget,
            "## Steps\n\n1. **Open** the app\n2. Read `README.md`\n\n> Keep voice enabled.\n\n```python\nprint('Friday')\n```",
        )
        self.assertIn("Steps", widget.text)
        self.assertIn("1. Open the app", widget.text)
        self.assertIn("2. Read README.md", widget.text)
        self.assertIn("▎ Keep voice enabled.", widget.text)
        self.assertIn("print('Friday')", widget.text)
        self.assertNotIn("##", widget.text)
        self.assertNotIn("**", widget.text)
        self.assertNotIn("```", widget.text)
        self.assertIn("md_heading2", widget.tags)
        self.assertIn("md_bold", widget.tags)
        self.assertIn("md_inline_code", widget.tags)
        self.assertIn("md_code_block", widget.tags)

    def test_renders_links_as_label_and_destination(self):
        widget = RecordingText()
        insert_markdown(widget, "See [the project](https://example.com/docs).")
        self.assertIn("the project (https://example.com/docs)", widget.text)
        self.assertNotIn("](", widget.text)
        self.assertIn("md_link", widget.tags)

    def test_plain_text_cleanup_removes_markers_without_losing_content(self):
        cleaned = clean_assistant_text("# Summary\n- **Keep** `voice`\n\n```py\nhello()\n```")
        self.assertIn("Summary", cleaned)
        self.assertIn("Keep voice", cleaned)
        self.assertIn("hello()", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("```", cleaned)


if __name__ == "__main__":
    unittest.main()
