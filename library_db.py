"""本地图书数据库模块。

使用 SQLite 存储每本书的元信息：
- isbn            主键
- title           书名（用于同名检测）
- author          作者
- category        分类
- condition       新旧程度（十品 / 九五 / 九品 / 八五 / 八品 / 有破损）
- location        物理存放位置索引（分类目录 + 可选备注）
- image_path      归档后照片路径
- created_at      首次入库时间
- updated_at      最近更新时间
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional


CONDITION_LEVELS = ["十品", "九五品", "九品", "八五品", "八品", "七品及以下", "有破损"]


@dataclass
class BookRecord:
    isbn: str
    title: str
    author: str
    category: str
    condition: str
    location: str
    image_path: str
    created_at: str
    updated_at: str


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class LibraryDB:
    """薄封装的 SQLite 仓库。"""

    def __init__(self, db_path: str = "library/library.db"):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS books (
                isbn        TEXT PRIMARY KEY,
                title       TEXT NOT NULL,
                author      TEXT NOT NULL,
                category    TEXT NOT NULL,
                condition   TEXT NOT NULL DEFAULT '未标注',
                location    TEXT NOT NULL,
                image_path  TEXT,
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_books_title ON books(title)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def find_by_isbn(self, isbn: str) -> Optional[BookRecord]:
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM books WHERE isbn = ?", (isbn,))
        row = cur.fetchone()
        return self._row_to_record(row) if row else None

    def find_by_title(self, title: str) -> List[BookRecord]:
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM books WHERE title = ? ORDER BY category, created_at",
            (title,),
        )
        return [self._row_to_record(r) for r in cur.fetchall()]

    def find_same_title_diff_category(self, title: str, exclude_isbn: str) -> List[BookRecord]:
        """找到与 title 同名但 ISBN 不同（即另一册）且可能分类不同的记录。"""
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM books WHERE title = ? AND isbn != ? ORDER BY category",
            (title, exclude_isbn),
        )
        return [self._row_to_record(r) for r in cur.fetchall()]

    def all_records(self) -> List[BookRecord]:
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM books ORDER BY category, title")
        return [self._row_to_record(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def upsert(
        self,
        isbn: str,
        title: str,
        author: str,
        category: str,
        condition: str,
        location: str,
        image_path: str,
    ) -> BookRecord:
        """存在则更新，不存在则插入。返回完整记录。"""
        existing = self.find_by_isbn(isbn)
        now = _now()
        cur = self._conn.cursor()
        if existing is None:
            cur.execute(
                """
                INSERT INTO books
                    (isbn, title, author, category, condition, location, image_path, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (isbn, title, author, category, condition, location, image_path, now, now),
            )
        else:
            cur.execute(
                """
                UPDATE books
                SET title = ?, author = ?, category = ?, condition = ?,
                    location = ?, image_path = ?, updated_at = ?
                WHERE isbn = ?
                """,
                (title, author, category, condition, location, image_path, now, isbn),
            )
        self._conn.commit()
        row = cur.execute("SELECT * FROM books WHERE isbn = ?", (isbn,)).fetchone()
        return self._row_to_record(row)

    def update_location(self, isbn: str, location: str, condition: Optional[str] = None) -> None:
        """更新存放位置索引，可选同时更新新旧程度。"""
        now = _now()
        cur = self._conn.cursor()
        if condition is not None:
            cur.execute(
                "UPDATE books SET location = ?, condition = ?, updated_at = ? WHERE isbn = ?",
                (location, condition, now, isbn),
            )
        else:
            cur.execute(
                "UPDATE books SET location = ?, updated_at = ? WHERE isbn = ?",
                (location, now, isbn),
            )
        self._conn.commit()

    # ------------------------------------------------------------------
    # 工具
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> BookRecord:
        return BookRecord(
            isbn=row["isbn"],
            title=row["title"],
            author=row["author"],
            category=row["category"],
            condition=row["condition"],
            location=row["location"],
            image_path=row["image_path"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
