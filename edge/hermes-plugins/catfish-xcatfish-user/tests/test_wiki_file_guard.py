"""12/26: 知识库页不许直接写文件。拦的样子都照真实发生过的写法 (名字换成示例)。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_DIR = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("wiki_file_guard", _DIR / "wiki_file_guard.py")
g = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g)

PAGE = "/Users/u/.catfish/wiki/entities/示例项目.md"
CODE_BLOCKED = [
    f"p='{PAGE}'\nt=open(p,encoding='utf-8').read()\nopen(p,'w',encoding='utf-8').write(t.replace('a','b'))",
    "import os\np=os.path.expanduser('~/.catfish/wiki/concepts/a.md')\nwith open(p, mode='a') as f:\n    f.write('x')",
    "import os\nw=os.path.expanduser('~/.catfish/wiki')\np=os.path.join(w,'entities','a.md')\nopen(p,'w').write('x')",
    "import os\nd=os.path.expanduser('~/.catfish/wiki/entities/')\nfor n in ['a.md','b.md']:\n    s=open(d+n).read()\n    open(d+n,'w').write(s)",
    "import glob,os\nfor p in glob.glob(os.path.expanduser('~/.catfish/wiki/entities/*.md')):\n    open(p,'w').write('x')",
    "from pathlib import Path\np = Path.home()/'.catfish'/'wiki'/'entities'/'a.md'\np.write_text('x')",
    "from pathlib import Path\nfor p in (Path.home()/'.catfish/wiki/concepts').glob('*.md'):\n    p.write_text(p.read_text()+'x')",
    f"import os\nopen('/tmp/x.md','w').write('x')\nos.replace('/tmp/x.md','{PAGE}')",
    f"import shutil\nshutil.copy('/tmp/x.md', '{PAGE}')",
    f"def save(p, t):\n    open(p,'w').write(t)\nsave('{PAGE}', 'x')",
    f"from hermes_tools import patch\npatch('{PAGE}', 'a', 'b')",
    f"terminal(\"sed -i '' 's/a/b/' {PAGE}\")",
    f"A, B = '{PAGE}', 'x'\nopen(A,'w').write(B)",
]
CODE_OK = [
    f"t=open('{PAGE}').read()\nprint(t[:100])",
    # 正常流程: 读页 → 改好存临时文件 → 交给 catfish_wiki_update(content_file)
    f"p='{PAGE}'\nt=open(p).read().replace('a','b')\nout='/Users/u/.hermes/cache/scratch/示例项目.md'\nopen(out,'w').write(t)",
    "import os,glob\ntmp='/tmp/s'\nfor p in glob.glob(os.path.expanduser('~/.catfish/wiki/entities/*.md')):\n    fp=os.path.join(tmp,os.path.basename(p))\n    open(fp,'w').write(open(p).read())",
    f"import shutil\nshutil.copy('{PAGE}', '/tmp/bak.md')",
    f"entry='改了 {PAGE}'\nopen('/Users/u/.catfish/outputs/说明.md','w').write(entry)",
    "open('/Users/u/.catfish/wiki/raw/files/x.md','w').write('x')",
    "这不是代码 (",
]


@pytest.mark.parametrize("code", CODE_BLOCKED)
def test_code_writes_blocked(code):
    assert g.blocks("execute_code", {"code": code}), code


@pytest.mark.parametrize("code", CODE_OK)
def test_code_reads_and_drafts_pass(code):
    assert not g.blocks("execute_code", {"code": code}), code


def test_path_kept_from_the_previous_call():
    assert not g.blocks("execute_code", {"code": f"WP='{PAGE}'\nw=open(WP).read()"}, "s1")
    assert g.blocks("execute_code", {"code": "open(WP,'w').write(w)"}, "s1")
    assert not g.blocks("execute_code", {"code": "open(WP,'w').write(w)"}, "别的会话")
    assert not g.blocks("execute_code", {"code": "WP='/tmp/a.md'\nopen(WP,'w').write(w)"}, "s1")


@pytest.mark.parametrize("cmd,bad", [
    (f"cat > {PAGE} <<'EOF'\nx\nEOF", True),
    (f"echo x >> '{PAGE}'", True),
    (f"sed -i '' 's/a/b/' {PAGE}", True),
    (f"cp /tmp/x.md {PAGE}", True),
    (f"echo x | tee -a {PAGE}", True),
    (f"python3 - <<'PY'\np='{PAGE}'\nopen(p,'w').write('x')\nPY", True),
    (f"cat {PAGE} | head", False),
    (f"cp {PAGE} /tmp/x.md", False),
    (f"grep -n 进度 {PAGE} > /tmp/out.txt", False),
    (f"sed -n '1,20p' {PAGE}", False),
])
def test_terminal(cmd, bad):
    assert g.blocks("terminal", {"command": cmd}) is bad


def test_file_tools():
    assert g.blocks("patch", {"path": "~/.catfish/wiki/entities/a.md", "old_string": "a", "new_string": "b"})
    assert g.blocks("write_file", {"path": PAGE, "content": "x"})
    assert g.blocks("patch", {"mode": "patch", "patch": f"*** Begin Patch\n*** Update File: {PAGE}\n-a\n+b\n*** End Patch"})
    assert not g.blocks("write_file", {"path": "/tmp/a.md", "content": PAGE})
    assert not g.blocks("read_file", {"path": PAGE})


def test_hook_message_points_to_the_right_tool():
    r = g.wiki_file_guard_hook(tool_name="patch", args={"path": PAGE}, session_id="s")
    assert r["action"] == "block" and "catfish_wiki_update" in r["message"] and "edits" in r["message"]
    assert g.wiki_file_guard_hook(tool_name="execute_code", args=None) is None
