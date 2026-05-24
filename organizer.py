"""图书信息查询与分类归档模块。

负责：
1. 根据 ISBN 向图书信息库查询分类（例如 文学 / 艺术 / 计算机 / ...）
2. 在本地按分类创建文件夹
3. 将原始照片移动/复制到对应分类目录
4. 查询本地 SQLite，检查是否已有同名书（不同分类）并提示合并
5. 记录"新旧程度"与"物理存放位置"索引

Provider 协议 + Mock / OpenLibrary 两种实现，以及带重试的客户端保持不变。
"""

from __future__ import annotations

import json
import os
import random
import shutil
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Protocol

try:
    import urllib.request
    import urllib.error
    _URL_AVAILABLE = True
except Exception:  # pragma: no cover
    _URL_AVAILABLE = False

from library_db import BookRecord, LibraryDB


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass
class BookInfo:
    isbn: str
    title: str
    author: str
    category: str


# ---------------------------------------------------------------------------
# Provider 协议
# ---------------------------------------------------------------------------
class BookInfoProvider(Protocol):
    def lookup(self, isbn: str) -> Optional[BookInfo]: ...


# ---------------------------------------------------------------------------
# Mock Provider（离线演示用）
# ---------------------------------------------------------------------------
class MockBookInfoProvider:
    """基于 ISBN 的内置模拟数据源。未命中时按 ISBN 哈希稳定分到一个分类。"""

    CATEGORIES = ["文学", "艺术", "计算机", "历史", "哲学", "经济", "科学", "童书"]

    FIXTURES = {
        "9787544270878": ("百年孤独", "加西亚·马尔克斯", "文学"),
        "9787544291170": ("人类简史", "尤瓦尔·赫拉利", "历史"),
        "9787111407010": ("代码大全", "Steve McConnell", "计算机"),
        "9787506365437": ("活着", "余华", "文学"),
        "9787532725694": ("小王子", "圣埃克苏佩里", "文学"),
    }

    def lookup(self, isbn: str) -> Optional[BookInfo]:
        time.sleep(0.3)
        if isbn in self.FIXTURES:
            title, author, category = self.FIXTURES[isbn]
            return BookInfo(isbn=isbn, title=title, author=author, category=category)
        seed = sum(ord(c) for c in isbn) if isbn else 0
        category = self.CATEGORIES[seed % len(self.CATEGORIES)]
        title = f"未知图书({isbn[-4:] if len(isbn) > 4 else isbn})"
        author = "未知"
        return BookInfo(isbn=isbn, title=title, author=author, category=category)


# ---------------------------------------------------------------------------
# 真实 Provider：通过 OpenLibrary API 查询
# ---------------------------------------------------------------------------
class OpenLibraryProvider:
    """使用 OpenLibrary 的 ISBN 接口。"""

    BASE = "https://openlibrary.org/api/books"

    def lookup(self, isbn: str, timeout: float = 5.0) -> Optional[BookInfo]:
        if not _URL_AVAILABLE:
            raise RuntimeError("urllib 不可用")
        url = f"{self.BASE}?bibkeys=ISBN:{isbn}&format=json&jscmd=data"
        req = urllib.request.Request(url, headers={"User-Agent": "home-book-scanner/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        key = f"ISBN:{isbn}"
        if key not in payload:
            return None
        data = payload[key]
        title = data.get("title", "")
        author = ", ".join(a.get("name", "") for a in data.get("authors", []))
        subjects = data.get("subjects", []) or []
        category = subjects[0].get("name", "其他") if subjects else "其他"
        return BookInfo(isbn=isbn, title=title, author=author, category=category)


# ---------------------------------------------------------------------------
# 带重试的查询封装
# ---------------------------------------------------------------------------
class RetryingBookClient:
    """对任意 Provider 增加重试机制。"""

    def __init__(
        self,
        provider: BookInfoProvider,
        retries: int = 3,
        backoff: float = 1.0,
        jitter: bool = True,
    ):
        self.provider = provider
        self.retries = max(1, retries)
        self.backoff = backoff
        self.jitter = jitter

    def lookup(self, isbn: str) -> Optional[BookInfo]:
        last_err: Optional[Exception] = None
        for attempt in range(1, self.retries + 1):
            try:
                result = self.provider.lookup(isbn)
                if result is not None:
                    return result
                return None
            except Exception as e:
                last_err = e
                sleep_for = self.backoff * (2 ** (attempt - 1))
                if self.jitter:
                    sleep_for += random.uniform(0, self.backoff)
                print(
                    f"[图书库] 查询失败 (第 {attempt}/{self.retries} 次): "
                    f"{e}; {sleep_for:.2f}s 后重试"
                )
                time.sleep(sleep_for)
        print(f"[图书库] 全部重试失败: {last_err}")
        return None


# ---------------------------------------------------------------------------
# 归档结果
# ---------------------------------------------------------------------------
@dataclass
class OrganizeResult:
    image_path: str
    record: BookRecord
    is_duplicate_isbn: bool
    same_title_others: List[BookRecord]


# ---------------------------------------------------------------------------
# 分类归档（集成数据库）
# ---------------------------------------------------------------------------
class BookOrganizer:
    """按图书分类归档 + 数据库索引 + 同名书冲突提示。"""

    def __init__(
        self,
        root_dir: str = "library",
        db: Optional[LibraryDB] = None,
        conflict_prompt: Optional[Callable[[BookInfo, List[BookRecord]], Optional[str]]] = None,
        condition_prompt: Optional[Callable[[BookInfo, Optional[str]], str]] = None,
    ):
        """
        root_dir:         归档根目录
        db:               LibraryDB 实例；为 None 时会自动创建 (root_dir/library.db)
        conflict_prompt:  当发现不同分类下有同名书时，向用户征求合并目标分类
                          签名：(info, existing_records) -> 新分类名或 None(不合并)
        condition_prompt: 采集"新旧程度"标签
                          签名：(info, existing_condition_or_None) -> 等级字符串
        """
        self.root_dir = root_dir
        os.makedirs(self.root_dir, exist_ok=True)
        self.db = db or LibraryDB(os.path.join(root_dir, "library.db"))
        self.conflict_prompt = conflict_prompt or self._default_conflict_prompt
        self.condition_prompt = condition_prompt or self._default_condition_prompt

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def organize(self, image_path: str, info: BookInfo) -> OrganizeResult:
        # 1. 垂直检查：数据库中是否已有同 ISBN 记录
        existing = self.db.find_by_isbn(info.isbn)
        is_duplicate_isbn = existing is not None

        # 2. 垂直检查：不同分类下是否有同名书
        same_title_others = self.db.find_same_title_diff_category(info.title, exclude_isbn=info.isbn)

        # 3. 征求"新旧程度"
        condition = self.condition_prompt(info, existing.condition if existing else None)

        # 4. 若存在同名不同分类的书，征求合并意见
        target_category = info.category
        if same_title_others:
            suggested = self.conflict_prompt(info, same_title_others)
            if suggested:
                target_category = suggested

        # 5. 物理归档
        final_image_path = self._move_image(image_path, info, target_category)

        # 6. 写入/更新数据库（location = 分类目录相对路径）
        location = self._safe_name(target_category)
        record = self.db.upsert(
            isbn=info.isbn,
            title=info.title,
            author=info.author,
            category=target_category,
            condition=condition,
            location=location,
            image_path=final_image_path,
        )

        if is_duplicate_isbn:
            print(f"[归档] 该书已在库中（ISBN={info.isbn}），已更新信息。")
        else:
            print(f"[归档] {info.title} ({info.author}) -> {location}")

        if same_title_others and target_category != info.category:
            print(f"[归档] 已按用户指示合并到分类: {target_category}")
            for r in same_title_others:
                if r.category != target_category:
                    self.db.update_location(r.isbn, location=self._safe_name(target_category))
                    print(f"  - 同步更新存放位置: {r.title} (ISBN={r.isbn})")

        return OrganizeResult(
            image_path=final_image_path,
            record=record,
            is_duplicate_isbn=is_duplicate_isbn,
            same_title_others=same_title_others,
        )

    # ------------------------------------------------------------------
    # 文件操作
    # ------------------------------------------------------------------
    def _move_image(self, image_path: str, info: BookInfo, category: str) -> str:
        category_dir = self._safe_name(category or "未分类")
        target_dir = os.path.join(self.root_dir, category_dir)
        os.makedirs(target_dir, exist_ok=True)

        base = os.path.basename(image_path)
        target_path = os.path.join(target_dir, base)
        if os.path.abspath(target_path) != os.path.abspath(image_path) and os.path.exists(target_path):
            stem, ext = os.path.splitext(base)
            target_path = os.path.join(target_dir, f"{stem}_{info.isbn}{ext}")

        if os.path.abspath(target_path) == os.path.abspath(image_path):
            return image_path
        shutil.copy2(image_path, target_path)
        return target_path

    # ------------------------------------------------------------------
    # 默认交互提示
    # ------------------------------------------------------------------
    @staticmethod
    def _default_condition_prompt(info: BookInfo, existing: Optional[str]) -> str:
        """命令行采集新旧程度。"""
        levels = ["十品", "九五品", "九品", "八五品", "八品", "七品及以下", "有破损"]
        print("\n========== 新旧程度标签 ==========")
        print(f"《{info.title}》  ISBN={info.isbn}")
        if existing:
            print(f"  当前库中标签：{existing}（回车保留）")
        for i, lv in enumerate(levels, 1):
            print(f"  {i}. {lv}")
        print("  0. 未标注")
        while True:
            raw = input("请选择编号（直接回车=未标注）: ").strip()
            if raw == "":
                return existing if existing else "未标注"
            if raw == "0":
                return "未标注"
            if raw.isdigit() and 1 <= int(raw) <= len(levels):
                return levels[int(raw) - 1]
            print("  输入无效，请重试。")

    @staticmethod
    def _default_conflict_prompt(info: BookInfo, existing: List[BookRecord]) -> Optional[str]:
        """发现不同分类下有同名书时，垂直提示用户决定是否合并。"""
        print("\n|||||||||||||||||||||||||||||||||||||")
        print(" 发现不同分类下有同名书，请确认是否合并物理位置：")
        print(f" 当前扫描：《{info.title}》 建议分类={info.category}")
        print(" 库中已有：")
        for r in existing:
            print(f"   - [{r.category}] {r.title}  ISBN={r.isbn}  位置={r.location}  新旧={r.condition}")
        print("|||||||||||||||||||||||||||||||||||||")
        print(" 操作选项：")
        print("   回车 = 不合并，保持当前建议分类")
        print("   输入目标分类名 = 合并到该分类（同步更新库中同名书的存放位置）")
        raw = input("请输入目标分类（或回车跳过）: ").strip()
        if not raw:
            return None
        return raw

    @staticmethod
    def _safe_name(name: str) -> str:
        bad = '<>:"/\\|?*'
        return "".join("_" if c in bad else c for c in name).strip() or "未分类"
