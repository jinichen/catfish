"""browser_evaluate 的返回值先在页面里按上限转成普通数据, 再传回 Python (12/03)。

12/03 小鲶在网页表格应用里跑 `return {..., selNow: SpreadsheetApp.view.getSelection()}`:
Playwright 的 page.evaluate 会把返回值整个序列化传回来, 而选区对象顺着引用连着整个工作簿模型 ——
一次调用把工具服务撑到 20 GB, 整台 Mac 换页卡死, 之后每个浏览器工具都等满 300 秒超时。
(测试页 5 万个单元格就让进程冲到 986 MB, 调完还占着 762 MB 不还。)

做法: evaluate_handle 只拿句柄 (不序列化), 再在页面里用下面的 JS 按层数 / 条数 / 字数 / 总节点数
截成普通数据; DOM 节点、函数、重复出现的对象换成一句描述。传回 Python 的东西有上限, 和页面多大无关。
"""
from __future__ import annotations

from typing import Any, Tuple

# 上限: 够小鲶看懂结构, 又不会把页面内部模型整个搬回来。
BOUNDED_LIMITS = {
    "maxDepth": 6,          # 嵌套层数
    "maxItems": 1000,       # 每个数组 / 对象最多展开几项 (抓表格行时一层几百项是常事)
    "maxStr": 4000,         # 单个字符串最多几个字
    "maxValues": 20000,     # 整个结果最多几个值 (含数字 / 字符串)
    "maxChars": 500000,     # 所有字符串加起来最多几个字
}

# 返回 [value, cut]: cut 为 true 表示有内容因为上限被省略了。
BOUNDED_SERIALIZE_JS = r"""
(v, lim) => {
  const seen = new WeakSet();
  let values = 0, chars = 0, cut = false;
  const ctor = (x) => { try { return (x.constructor && x.constructor.name) || 'Object'; } catch (e) { return 'Object'; } };
  const out = (x, depth) => {
    if (++values > lim.maxValues) { cut = true; return '…'; }
    if (x === null || x === undefined) return null;
    const t = typeof x;
    if (t === 'string') {
      const room = Math.min(lim.maxStr, lim.maxChars - chars);
      if (room <= 0) { cut = true; return '…'; }
      if (x.length > room) { cut = true; chars += room; return x.slice(0, room) + `…(共 ${x.length} 字)`; }
      chars += x.length;
      return x;
    }
    if (t === 'boolean') return x;
    if (t === 'number') return Number.isFinite(x) ? x : String(x);
    if (t === 'bigint' || t === 'symbol') return x.toString();
    if (t === 'function') return `[函数 ${x.name || '匿名'}]`;
    if (typeof window !== 'undefined' && x === window) return '[window]';
    if (typeof Node !== 'undefined' && x instanceof Node) {
      if (x.nodeType === 3) return `[文本节点 ${JSON.stringify((x.textContent || '').slice(0, 80))}]`;
      const el = x;
      let d = (el.tagName || el.nodeName || 'node').toLowerCase();
      if (el.id) d += '#' + el.id;
      if (typeof el.className === 'string' && el.className.trim()) d += '.' + el.className.trim().split(/\s+/).slice(0, 3).join('.');
      return `[元素 ${d}]`;
    }
    if (seen.has(x)) return `[已出现过的 ${ctor(x)}]`;
    if (x instanceof Date) return isNaN(x) ? 'Invalid Date' : x.toISOString();
    if (x instanceof RegExp || x instanceof Error) return String(x);
    const isList = Array.isArray(x) || ArrayBuffer.isView(x) || x instanceof Set;
    if (depth >= lim.maxDepth) {
      cut = true;
      if (isList) return `[${ctor(x)} ${x.length ?? x.size} 项]`;
      if (x instanceof Map) return `[Map ${x.size} 项]`;
      return `[${ctor(x)} 对象]`;
    }
    seen.add(x);
    if (isList) {
      const arr = x instanceof Set ? Array.from(x) : x;
      const n = arr.length;
      const res = [];
      for (let i = 0; i < Math.min(n, lim.maxItems); i++) res.push(out(arr[i], depth + 1));
      if (n > lim.maxItems) { cut = true; res.push(`…还有 ${n - lim.maxItems} 项`); }
      return res;
    }
    const res = {};
    let entries;
    if (x instanceof Map) entries = Array.from(x.entries()).map(([k, val]) => [String(k), () => val]);
    else {
      let keys = [];
      try { keys = Object.keys(x); } catch (e) { return `[${ctor(x)} 对象]`; }
      entries = keys.map((k) => [k, () => x[k]]);
    }
    const total = entries.length;
    for (const [k, get] of entries.slice(0, lim.maxItems)) {
      let val;
      try { val = get(); } catch (e) { val = `[读取出错 ${e && e.message ? e.message : e}]`; }
      res[k] = out(val, depth + 1);
    }
    if (total > lim.maxItems) { cut = true; res['…'] = `还有 ${total - lim.maxItems} 个键`; }
    return res;
  };
  const value = out(v, 0);
  return [value, cut];
}
"""


def evaluate_bounded(page: Any, expression: str) -> Tuple[Any, bool]:
    """跑 expression (语义同 page.evaluate: 表达式或函数, Promise 会等), 返回 (有上限的值, 是否截过)。"""
    handle = page.evaluate_handle(expression)
    try:
        value, cut = handle.evaluate(BOUNDED_SERIALIZE_JS, BOUNDED_LIMITS)
    finally:
        try:
            handle.dispose()
        except Exception:  # noqa: BLE001  页面已经跳走等, 句柄自然失效
            pass
    return value, bool(cut)
