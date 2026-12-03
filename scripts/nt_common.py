"""NT 读取的两个入口共用的东西：分片发现、密钥派生、列探测。

为什么要单独一个模块：`nt_decrypt.py`（messages / sessions / CLI 那条路）和
`export_chat_html.py`（导出那条路）**各自实现过同名函数，而它们并不相同**。
差异不会报错，只在边界处让两条路给出不同结果：

* `discover_message_shards` 的**契约**不同——`nt_decrypt` 版在 glob 不到分片时返回
  `[配置的那个库]`（永不返回空），导出器版返回空表、由调用点
  `if not shards: shards = [db_path]` 自己补。补偿写在调用点意味着**任何新调用方
  忘了它就会静默拿到零个分片**。
* `derive_database_key` 两份的代码逐字相同，只有 docstring 不同——纯重复。
* `table_columns` 也逐字相同（两份都是我加的）。

所以这里只留一份实现，**契约取更安全的那一版**（下面的 docstring 各自写明）。
导入本模块不需要 sqlcipher3：这几个函数都不连数据库。
"""

import pathlib
import re
from pathlib import Path

# 与 message_*.db 同目录、但不是消息分片的派生库。
SHARD_EXCLUDED = {'message_fts.db', 'message_resource.db'}

# 消息行的"锚点"列：任意一列在场，一行才谈得上身份与顺序。
#
# **两处语义，顺序只对其中一处有意义**：
#   * 身份/模式检查——`nt_decrypt` 用它判断"这个分片是不是根本没有消息表该有的列"，
#     这一处是集合语义，顺序无关。
#   * `ORDER BY`——两个读取入口都按这个顺序排：`create_time` 优先。这一处顺序**就是
#     行为**：把 `local_id` 排到前面会让会话顺序变成另一回事，而且没有任何报错。
#
# 收在这里是因为它原本有三份：`nt_decrypt` 一份具名、同文件里 `ORDER BY` 又写了一份
# 字面量、`export_chat_html` 再写一份。三份一致时看不出问题，谁改了一处的顺序，
# 另一处就静默按别的顺序排消息——正是 `nt_common` 存在的理由那类分叉。
MESSAGE_ANCHOR_COLUMNS = ('create_time', 'local_id', 'server_id')


def discover_message_shards(db_path):
    """配置库旁边的每一个 NT 消息分片。

    **永不返回空表**：glob 不到任何分片时返回 `[db_path]` 本身。调用方不必自己
    兜底——两份实现里原本只有一份保证这一点，而导出器是在调用点补的。
    """
    path = Path(db_path)
    if not path.parent.is_dir():
        return [str(path)]
    shards = sorted(str(p) for p in path.parent.glob('message_*.db')
                    if p.name.lower() not in SHARD_EXCLUDED)
    return shards or [str(path)]


_KEY_MAP_CACHE = {'mtime': None, 'map': {}}


def scan_key_map():
    """配置里的「盐 → 该库 enc_key」映射；没有/解不开就返回空 dict。

    缓存在进程内，按配置文件 mtime 失效——`derive_database_key` 每个库都会调，
    每次都读盘+解密会明显拖慢查询。
    """
    import json
    import os
    try:
        from _utils import load_config, decrypt_lock
        cfg_path = pathlib.Path(os.path.expanduser('~')) / '.weflow-cli' / 'config.json'
        mtime = cfg_path.stat().st_mtime_ns if cfg_path.exists() else None
        if _KEY_MAP_CACHE['mtime'] == mtime:
            return _KEY_MAP_CACHE['map']
        # 同一条语句里就解密（仓库约定：加密键不能先把密文当变量拿出去，见 encrypted_config_test）
        raw_enc = (load_config() or {}).get('dbKeyMap') or ''
        mapping = {}
        if raw_enc:
            try:
                decoded = decrypt_lock(raw_enc) if raw_enc.startswith('lock:') else raw_enc
                parsed = json.loads(decoded)
                if isinstance(parsed, dict):
                    mapping = {str(k).lower(): str(v).lower() for k, v in parsed.items()}
            except Exception:
                mapping = {}
        _KEY_MAP_CACHE['mtime'] = mtime
        _KEY_MAP_CACHE['map'] = mapping
        return mapping
    except Exception:
        return {}


def derive_database_key(path, fallback_key, fallback_salt, passphrase=''):
    """每分片的 SQLCipher 密钥（微信 4.1.12.26+）。

    顺序：
      1. **配置里的 dbKeyMap**：按该库自己的 salt 精确命中 —— 这是 `dbkey --scan`
         扫出来的，不依赖 passphrase，也不依赖客户端行为
      2. passphrase 与**该库自己的** 16 字节文件头 salt 做 PBKDF2-HMAC-SHA512
      3. 都没命中 → 原样返回配置里那一对（老安装的分片 0 就是这么开的）

    第 1 条不命中时行为与从前完全一致，所以老配置不受影响。
    """
    import hashlib

    try:
        with open(path, 'rb') as fh:
            salt = fh.read(16)
    except OSError:
        return fallback_key, fallback_salt
    if len(salt) != 16:
        return fallback_key, fallback_salt

    salt_hex = salt.hex()
    mapped = scan_key_map().get(salt_hex)
    if mapped:
        return mapped, salt_hex

    if not passphrase:
        return fallback_key, fallback_salt
    try:
        raw_passphrase = bytes.fromhex(passphrase)
        key = hashlib.pbkdf2_hmac('sha512', raw_passphrase, salt, 256000, 32).hex()
        return key, salt_hex
    except ValueError:
        return fallback_key, fallback_salt


def table_columns(cursor, table):
    """`table` 的列名，取不到就返回空集合。

    消息表的列在不同微信版本之间会增删，所以读之前要问一句——直接按位置取字段的话，
    少一列会让后面每个字段都错位，而且不报错。
    """
    try:
        rows = cursor.execute('PRAGMA table_info("%s")' % table).fetchall()
    except Exception:
        return set()
    return {row[1] for row in rows}


#: zstd frame magic。`message_content` 在 4.x 里**可能被压缩**（issue #12）。
ZSTD_MAGIC = bytes([0x28, 0xB5, 0x2F, 0xFD])


def decode_content(value):
    """`message_content` → 文本。**所有读消息的脚本都该走这里。**

    三种形态都要接：`str`（老格式，直接返回）、zstd frame（4.x 压缩后存的）、
    以及普通 bytes。解不出就回空串——调用方拿到的永远是字符串，不需要自己判断类型。

    为什么要一个公共函数：这条规则以前散在五个脚本里，其中四个写的是
    `if not isinstance(content, str): continue`，于是**压缩正文被整条跳过**——
    消息不进索引、不进待办、不进年度统计，而且不报错（issue #12 同源）。
    """
    if isinstance(value, str):
        return value
    if not value:
        return ''
    try:
        data = bytes(value)
    except Exception:
        return ''
    if data[:4] == ZSTD_MAGIC:
        try:
            import zstandard
            try:
                return zstandard.ZstdDecompressor().decompress(data).decode('utf-8', 'ignore')
            except zstandard.ZstdError:
                # 一次性解压要求帧头写明原始长度；没写的帧（流式写入）只能走流式读。
                import io
                reader = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data))
                return reader.read().decode('utf-8', 'ignore')
        except Exception:
            # 声称是 zstd 但内容坏了：回退成按字节解码，不抛也不丢整条消息。
            return data.decode('utf-8', 'ignore')
    return data.decode('utf-8', 'ignore')


# ---- 合并转发 / 表情的结构化解析 ------------------------------------------------
#
# 两条读取路径（nt_decrypt 的 JSON 与 export_chat_html 的 HTML）共用这一份，
# 免得又长出两套各自出错的解析。
#
# 合并转发（appmsg type 19）的真实结构（2026-12 实测 4.x）：
#   <appmsg><title/><des/><type>19</type><recorditem>转义后的 XML</recorditem></appmsg>
#   转义 XML = <recordinfo><title/><desc/><datalist count="N">
#                <dataitem datatype="2" dataid="..."><datadesc/><sourcename/>
#                  <sourcetime/><srcMsgCreateTime/><fullmd5/><cdndataurl/>...</dataitem>
#              </datalist></recordinfo>
#   嵌套转发（datatype 17）在 dataitem 里再带一份 <recordxml><recordinfo>…</recordinfo></recordxml>。

RECORD_ITEM_LABELS = {
    1: '文本', 2: '图片', 3: '语音', 4: '视频', 5: '链接', 6: '位置', 7: '音乐',
    8: '文件', 16: '名片', 17: '聊天记录', 19: '小程序', 22: '视频号',
    37: '表情',   # 实测 datadesc 为“[动画表情]”
}
RECORD_MAX_DEPTH = 5


def _xml_child_text(node, tag):
    child = node.find(tag)
    if child is None or child.text is None:
        return ''
    return child.text.strip()


def _parse_recordinfo_xml(xml_text, depth=0):
    import xml.etree.ElementTree as ET
    text = (xml_text or '').strip()
    if not text:
        return None
    if '<recordinfo' not in text and '&lt;recordinfo' in text:
        import html as _html
        text = _html.unescape(text)
    text = text.replace('<![CDATA[', '').replace(']]>', '')
    start = text.find('<recordinfo')
    end = text.rfind('</recordinfo>')
    if start < 0 or end < 0:
        return None
    try:
        root = ET.fromstring(text[start:end + len('</recordinfo>')])
    except ET.ParseError:
        # 调用方可能已把整段反转义过（HTML 导出器会对 `&lt;` 连解两次），正文里的
        # `&`/`<` 变成裸字符，严格解析必然失败。退到逐条正则提取，不丢整条转发。
        return _parse_recordinfo_loose(text[start:end + len('</recordinfo>')])
    items = []
    datalist = root.find('datalist')
    for node in (datalist.findall('dataitem') if datalist is not None else []):
        try:
            datatype = int(node.get('datatype') or 0)
        except ValueError:
            datatype = 0
        item = {
            'type': datatype,
            'label': RECORD_ITEM_LABELS.get(datatype, '类型 %d' % datatype),
            'sender': _xml_child_text(node, 'sourcename'),
            'time': _xml_child_text(node, 'sourcetime'),
            'text': _xml_child_text(node, 'datadesc'),
        }
        title = _xml_child_text(node, 'datatitle')
        if title:
            item['title'] = title
        created = _xml_child_text(node, 'srcMsgCreateTime')
        if created.isdigit():
            item['createTime'] = int(created)
        for src, dst in (('fullmd5', 'md5'), ('datafmt', 'format'), ('link', 'url')):
            value = _xml_child_text(node, src)
            if value:
                item[dst] = value
        if datatype == 17 and depth < RECORD_MAX_DEPTH:
            nested_xml = node.find('recordxml')
            if nested_xml is not None:
                nested = _parse_recordinfo_xml(
                    ET.tostring(nested_xml, encoding='unicode'), depth + 1)
                if nested:
                    item['forward'] = nested
        items.append(item)
    return {
        'title': _xml_child_text(root, 'title'),
        'desc': _xml_child_text(root, 'desc'),
        'items': items,
    }


def _loose_tag(fragment, tag):
    import html as _html
    match = re.search(r'<%s(?:\s[^>/]*)?>(.*?)</%s>' % (tag, tag), fragment, re.S)
    return _html.unescape(match.group(1).strip()) if match else ''


def _parse_recordinfo_loose(text):
    """正则版：只取平铺字段，嵌套转发（datatype 17）只留标签，不递归。"""
    body = re.sub(r'<recordxml>.*?</recordxml>', '', text, flags=re.S)
    head = body.split('<datalist', 1)[0]
    items = []
    for chunk in re.split(r'<dataitem\b', body)[1:]:
        chunk = chunk.split('</dataitem>', 1)[0]
        m = re.match(r'[^>]*datatype="(\d+)"', chunk)
        datatype = int(m.group(1)) if m else 0
        item = {
            'type': datatype,
            'label': RECORD_ITEM_LABELS.get(datatype, '类型 %d' % datatype),
            'sender': _loose_tag(chunk, 'sourcename'),
            'time': _loose_tag(chunk, 'sourcetime'),
            'text': _loose_tag(chunk, 'datadesc'),
        }
        title = _loose_tag(chunk, 'datatitle')
        if title:
            item['title'] = title
        created = _loose_tag(chunk, 'srcMsgCreateTime')
        if created.isdigit():
            item['createTime'] = int(created)
        for src, dst in (('fullmd5', 'md5'), ('datafmt', 'format'), ('link', 'url')):
            value = _loose_tag(chunk, src)
            if value:
                item[dst] = value
        items.append(item)
    if not items:
        return None
    return {'title': _loose_tag(head, 'title'), 'desc': _loose_tag(head, 'desc'), 'items': items}


def parse_merged_forward(content):
    """合并转发消息正文 → {title, desc, items[]}；不是合并转发或解析不了回 None。

    每个 item：type/label/sender/time/text，另有可选 title/createTime/md5/format/url，
    嵌套转发在 item['forward'] 里递归同样的结构。
    """
    text = content or ''
    match = re.search(r'<recorditem>(.*?)</recorditem>', text, re.S)
    if not match:
        return None
    return _parse_recordinfo_xml(match.group(1))


def format_merged_forward(record, indent=0, limit=None):
    """结构化转发 → 多行可读文本（给 parsedContent / txt 用）。"""
    lines = []
    pad = '  ' * indent
    for item in record.get('items', []):
        who = item.get('sender') or '?'
        if item.get('type') == 1:
            body = item.get('text', '')
        elif item.get('type') == 17:
            body = '[聊天记录] ' + (item.get('forward', {}).get('title') or item.get('text', ''))
        else:
            detail = item.get('title') or item.get('text') or ''
            body = '[%s]%s' % (item['label'], (' ' + detail) if detail else '')
        lines.append('%s%s: %s' % (pad, who, body))
        if item.get('type') == 17 and item.get('forward'):
            lines.extend(format_merged_forward(item['forward'], indent + 1).splitlines())
        if limit and len(lines) >= limit:
            lines.append(pad + '…')
            break
    return '\n'.join(lines)


EMOJI_FIELDS = ('md5', 'cdnurl', 'thumburl', 'encrypturl', 'aeskey', 'externurl',
                'externmd5', 'width', 'height', 'productid', 'len')


def parse_emoji(content):
    """表情消息正文（<emoji .../>）→ 字段字典；取不到回 None。"""
    match = re.search(r'<emoji\b([^>]*)/?>', content or '', re.S)
    if not match:
        return None
    import html as _html
    attrs = dict((k, _html.unescape(v)) for k, v in re.findall(r'(\w+)="([^"]*)"', match.group(1)))
    out = {k: attrs[k] for k in EMOJI_FIELDS if attrs.get(k)}
    return out or None
