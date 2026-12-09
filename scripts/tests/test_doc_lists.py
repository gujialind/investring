"""手工清单守门（#1061 Phase 1 / #1041）：只判「集合是否一致」，不判语义。

两份清单各有一个副本来源，本文件让副本与来源双向对账：

- 迁移可逆性速查表 ↔ ``backend/alembic/versions/*.py`` 的 revision 集合
- 版本同步矩阵 ↔ ``scripts/release.py`` 的 ``render_file_edits()`` 实际写入的文件集合

语义（downgrade 风险是否写得对、风险列是否仍成立）不在本文件判定范围内，由评审负责。
"""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ROLLBACK_DOC = ROOT / "docs/runbooks/deploy-rollback.md"
VERSIONING_DOC = ROOT / "docs/reference/versioning.md"
ALEMBIC_DIR = ROOT / "backend/alembic/versions"
RELEASE_SCRIPT = ROOT / "scripts/release.py"

ATX = re.compile(r"^(#{1,6})[ \t]+(.*)$", re.MULTILINE)
REVISION = re.compile(r"^revision\s*(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", re.MULTILINE)
REVISION_ID = re.compile(r"^\d{4}$")
TABLE_REVISION = re.compile(r"^\|\s*(\d{4})\s*\|", re.MULTILINE)
FIRST_CELL = re.compile(r"^\|(.+?)\|", re.MULTILINE)
BACKTICKED = re.compile(r"`([^`]+)`")
VERSION_SUFFIXES = (".toml", ".json", ".py")
# 版本同步矩阵里不由 release.py 文本替换、但必须留在表里的两行；新增此类行须同步改这里并写明理由。
MATRIX_EXCEPTIONS = {
    "backend/openapi.json": "由 export_openapi.py 重导出生成，不经文本替换",
    "backend/app/main.py": "运行时读根 VERSION，不被发布脚本写入",
}
# 矩阵允许的简写：只写文件名时按下列模块根解析（表里 `package-lock.json` 即属此类）。
SHORTHAND_DIRS = ("", "backend/", "frontend/", "ir-cli/")


def section(text: str, title_prefix: str) -> str:
    """取标题以 ``title_prefix`` 开头的章节正文，到下一个同级或更高级标题为止。"""
    headings = list(ATX.finditer(text))
    for index, heading in enumerate(headings):
        if not heading[2].strip().startswith(title_prefix):
            continue
        level = len(heading[1])
        end = len(text)
        for following in headings[index + 1:]:
            if len(following[1]) <= level:
                end = following.start()
                break
        return text[heading.start():end]
    return ""


def alembic_revisions():
    revisions = {}
    for path in sorted(ALEMBIC_DIR.glob("*.py")):
        found = REVISION.findall(path.read_text(encoding="utf-8"))
        assert len(found) == 1, f"{path.name} 的 revision 声明应恰好 1 处，实际 {len(found)} 处"
        revisions[path.name] = found[0]
    return revisions


def rollback_table_revisions():
    text = ROLLBACK_DOC.read_text(encoding="utf-8")
    body = section(text, "4.3")
    assert body, "docs/runbooks/deploy-rollback.md 找不到 §4.3 迁移可逆性速查表"
    return TABLE_REVISION.findall(body)


def release_module():
    spec = importlib.util.spec_from_file_location("release", RELEASE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def release_version_targets():
    """让 render_file_edits() 用假内容跑一遍，取它实际会写入的文件集合。"""

    def reader(path):
        name = path.name
        if name == "VERSION":
            return "0.0.0\n"
        if name == "pyproject.toml":
            return 'version = "0.0.0"\n'
        if name == "package.json":
            return '{\n  "version": "0.0.0"\n}\n'
        if name == "package-lock.json":
            return '{\n  "version": "0.0.0",\n  "packages": {"": {"version": "0.0.0"}}\n}\n'
        raise AssertionError(f"release.py 开始写入未登记的版本文件类型：{path}（同步更新版本同步矩阵与本测试）")

    edits = release_module().render_file_edits("9.9.9", reader=reader)
    return {path.relative_to(ROOT).as_posix() for path, _, _ in edits}


def matrix_tokens():
    text = VERSIONING_DOC.read_text(encoding="utf-8")
    body = section(text, "版本同步矩阵")
    assert body, "docs/reference/versioning.md 找不到「版本同步矩阵」章节"
    tokens = []
    for cell in FIRST_CELL.findall(body):
        for token in BACKTICKED.findall(cell):
            if token == "VERSION" or token.endswith(VERSION_SUFFIXES):
                tokens.append(token)
    return body, tokens


def resolve(token: str):
    for prefix in SHORTHAND_DIRS:
        if (ROOT / (prefix + token)).is_file():
            return prefix + token
    return None


def test_every_migration_file_declares_one_unique_revision():
    revisions = alembic_revisions()
    assert revisions, "backend/alembic/versions/ 下没有找到任何迁移文件"
    assert len(set(revisions.values())) == len(revisions), f"revision 重复：{revisions}"
    for name, revision in revisions.items():
        assert REVISION_ID.match(revision), f"{name} 的 revision {revision!r} 不是四位数字形态，需同步更新本守门"


def test_rollback_table_covers_every_migration():
    declared = set(alembic_revisions().values())
    documented = rollback_table_revisions()
    assert len(documented) == len(set(documented)), f"速查表有重复行：{documented}"
    missing = sorted(declared - set(documented))
    extra = sorted(set(documented) - declared)
    assert not missing, f"迁移未登记进 docs/runbooks/deploy-rollback.md §4.3：{missing}"
    assert not extra, f"速查表登记了不存在的 revision：{extra}"


def test_version_matrix_lists_every_file_the_release_script_writes():
    _, tokens = matrix_tokens()
    documented = {resolve(token) for token in tokens}
    targets = release_version_targets()
    assert targets, "release.render_file_edits() 没有返回任何版本文件"
    missing = sorted(targets - documented)
    assert not missing, f"发布脚本写入但版本同步矩阵未登记：{missing}"


def test_version_matrix_only_lists_real_and_owned_files():
    _, tokens = matrix_tokens()
    assert tokens, "版本同步矩阵第一列没有解析出任何版本文件"
    targets = release_version_targets()
    problems = []
    for token in tokens:
        resolved = resolve(token)
        if resolved is None:
            problems.append(f"{token}（仓库里不存在）")
        elif resolved not in targets and resolved not in MATRIX_EXCEPTIONS:
            problems.append(f"{token}（既不由 release.py 写入，也不在 MATRIX_EXCEPTIONS）")
    assert not problems, f"版本同步矩阵有无法对账的行：{problems}"


@pytest.mark.parametrize("path", sorted(MATRIX_EXCEPTIONS))
def test_matrix_exceptions_still_exist(path):
    assert (ROOT / path).is_file(), f"MATRIX_EXCEPTIONS 里的 {path} 已不存在，请同步更新矩阵与本测试"
