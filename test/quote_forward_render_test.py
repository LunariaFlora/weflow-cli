"""引用 / 合并转发渲染的测试（合成 XML）。

引用部分仍是合成 XML；合并转发的 fixture 按 2026-12 实测的 4.x 真实结构编写（内容编造）。
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parent / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

spec = importlib.util.spec_from_file_location('export_chat_html', SCRIPTS / 'export_chat_html.py')
ech = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ech)

QUOTE = """<msg><appmsg>
  <title>好的，我明天发你</title>
  <type>57</type>
  <refermsg><displayname>联系人A</displayname><content>会议纪要发了吗？</content></refermsg>
</appmsg></msg>"""

# 2026-12 起有了真实样本：recorditem 里是**转义后的** recordinfo，条目正文在 datadesc，
# 发送人在 sourcename（旧版本测试按 <title> 取，是没有样本时的猜测，真实数据一条也取不到）。
FORWARD = ('<msg><appmsg><title>群聊的聊天记录</title><type>19</type><recorditem>'
           '&lt;recordinfo&gt;&lt;title&gt;群聊的聊天记录&lt;/title&gt;&lt;datalist count="2"&gt;'
           '&lt;dataitem datatype="1"&gt;&lt;datadesc&gt;第一句&lt;/datadesc&gt;'
           '&lt;sourcename&gt;联系人A&lt;/sourcename&gt;&lt;/dataitem&gt;'
           '&lt;dataitem datatype="1"&gt;&lt;datadesc&gt;第二句 &amp;lt;script&amp;gt;&lt;/datadesc&gt;'
           '&lt;sourcename&gt;我&lt;/sourcename&gt;&lt;/dataitem&gt;'
           '&lt;/datalist&gt;&lt;/recordinfo&gt;</recorditem></appmsg></msg>')


class QuoteTest(unittest.TestCase):
    def test_renders_quoted_text_and_my_reply(self):
        html = ech.render_quote(QUOTE)
        self.assertIsNotNone(html)
        self.assertIn('会议纪要发了吗', html)
        self.assertIn('好的，我明天发你', html)
        self.assertIn('联系人A', html)
        self.assertIn('msg-quote', html)

    def test_placeholder_displayname_is_hidden(self):
        """真实样本里 displayname 可能是 "."（2108 条引用里大量如此）。

        直接显示会变成"引用（.）：…"，比不显示更糟——这条来自真实数据，不是想象。
        """
        xml = ('<msg><appmsg><title>收到</title><refermsg><displayname>.</displayname>'
               '<content>原话在这</content></refermsg></appmsg></msg>')
        html = ech.render_quote(xml) or ''
        self.assertIn('原话在这', html)
        self.assertNotIn('（.）', html)

    def test_empty_returns_none(self):
        self.assertIsNone(ech.render_quote(''))

    def test_garbage_returns_none(self):
        self.assertIsNone(ech.render_quote('not xml at all'))

    def test_escapes_injected_tags(self):
        evil = ('<msg><appmsg><title>&lt;script&gt;alert(1)&lt;/script&gt;</title>'
                '<refermsg><content>&lt;b&gt;x&lt;/b&gt;</content></refermsg></appmsg></msg>')
        html = ech.render_quote(evil) or ''
        self.assertNotIn('<script>', html)


class ForwardTest(unittest.TestCase):
    def test_counts_and_lists_items(self):
        html = ech.render_merged_forward(FORWARD)
        self.assertIsNotNone(html)
        self.assertIn('（2 条）', html)
        self.assertIn('第一句', html)
        self.assertIn('第二句', html)
        self.assertIn('联系人A', html)
        self.assertIn('<details', html)
        self.assertNotIn('<script>', html)

    def test_no_recorditem_returns_none(self):
        self.assertIsNone(ech.render_merged_forward('<msg><appmsg><title>x</title></appmsg></msg>'))

    def test_recorditem_without_titles_returns_none(self):
        html = ech.render_merged_forward('<msg><recorditem></recorditem></msg>')
        self.assertIsNone(html)


if __name__ == '__main__':
    unittest.main()


class ForwardAlreadyUnescapedTest(unittest.TestCase):
    """HTML 导出器会先把 `&lt;` 连解两次，转发正文里的 `&` 变成裸字符——严格 XML 解析会失败。
    2026-12 实测一天 4 条转发里有 2 条因此退化成普通卡片。"""

    def test_bare_ampersand_still_expands(self):
        content = ('<msg><appmsg><title>群聊的聊天记录</title><type>19</type><recorditem>'
                   '<recordinfo><title>群聊的聊天记录</title><datalist count="2">'
                   '<dataitem datatype="1"><datadesc>A & B 一起</datadesc><sourcename>联系人A</sourcename></dataitem>'
                   '<dataitem datatype="2"><datadesc></datadesc><sourcename>联系人B</sourcename></dataitem>'
                   '</datalist></recordinfo></recorditem></appmsg></msg>')
        html = ech.render_merged_forward(content)
        self.assertIsNotNone(html)
        self.assertIn('（2 条）', html)
        self.assertIn('A &amp; B 一起', html)
        self.assertIn('[图片]', html)
