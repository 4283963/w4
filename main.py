"""家庭旧书整理：命令行入口。

流程：
1. scanner        打开摄像头拍摄图书背面
2. barcode_reader 识别 ISBN 条码
3. organizer      查询图书信息 -> 采集新旧程度 -> 同名书冲突提示 -> 按分类归档并写库

BookOrganizer 内部集成了：
- 同 ISBN 去重（已存在则更新）
- 不同分类下同书名冲突检测（垂直提示用户合并）
- 新旧程度标签采集
- SQLite 本地索引
"""

import argparse
import sys

from scanner import CameraScanner
from barcode_reader import BarcodeReader
from organizer import (
    BookOrganizer,
    MockBookInfoProvider,
    OpenLibraryProvider,
    RetryingBookClient,
)


def _parse_args():
    p = argparse.ArgumentParser(description="家庭旧书整理：扫描 -> 识别 -> 归档")
    p.add_argument("--camera", type=int, default=0, help="摄像头索引")
    p.add_argument("--scans-dir", default="scans", help="拍摄照片暂存目录")
    p.add_argument("--library-dir", default="library", help="归档根目录（含 library.db）")
    p.add_argument(
        "--provider",
        choices=["mock", "openlibrary"],
        default="mock",
        help="图书信息库；默认 mock（离线演示）",
    )
    p.add_argument("--no-preview", action="store_true", help="不显示预览，直接拍一张")
    p.add_argument(
        "--non-interactive",
        action="store_true",
        help="非交互模式（测试用）：新旧程度使用默认值，冲突不合并",
    )
    return p.parse_args()


def _non_interactive_condition_prompt(info, existing):
    """非交互：已存在则保留，否则填'未标注'。"""
    return existing or "未标注"


def _non_interactive_conflict_prompt(info, existing):
    """非交互：不合并，返回 None 让归档用建议分类。"""
    print(f"  [非交互] 发现同名书 {len(existing)} 册，跳过合并。")
    return None


def main() -> int:
    args = _parse_args()

    scanner = CameraScanner(camera_index=args.camera, output_dir=args.scans_dir)
    reader = BarcodeReader(symbols=["EAN13"])

    if args.provider == "mock":
        provider = MockBookInfoProvider()
    else:
        provider = OpenLibraryProvider()
    client = RetryingBookClient(provider, retries=3, backoff=1.0)

    extra_kwargs = {}
    if args.non_interactive:
        extra_kwargs["condition_prompt"] = _non_interactive_condition_prompt
        extra_kwargs["conflict_prompt"] = _non_interactive_conflict_prompt
    organizer = BookOrganizer(root_dir=args.library_dir, **extra_kwargs)

    print("=== 家庭旧书整理 ===")
    print("按 [空格] 拍照，按 [q] 取消。Ctrl+C 退出。")
    try:
        while True:
            print("\n--------------------------------------------------")
            print("请将图书背面条码对准摄像头…")
            if args.no_preview:
                image_path = scanner.capture_once()
            else:
                image_path = scanner.preview_and_capture()

            if not image_path:
                print("未拍摄照片，结束。")
                break

            result = reader.read(image_path)
            if result is None:
                print("识别失败，可尝试重新拍摄。")
                continue

            info = client.lookup(result.data)
            if info is None:
                print("图书信息查询失败，跳过归档。")
                continue

            org_result = organizer.organize(image_path, info)

            # 终端概要
            print(f"\n[概要] 书名={org_result.record.title}")
            print(f"[概要] 分类={org_result.record.category}  位置索引={org_result.record.location}")
            print(f"[概要] 新旧程度={org_result.record.condition}")
            if org_result.is_duplicate_isbn:
                print("[概要] 状态=已存在（信息已更新）")
            if org_result.same_title_others:
                print(f"[概要] 同名书={len(org_result.same_title_others)} 册已在其他分类中")

            again = input("\n继续扫描下一本？(y/N): ").strip().lower()
            if again != "y":
                break
    except KeyboardInterrupt:
        print("\n用户中断。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
