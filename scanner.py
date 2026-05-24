import os
import time
from datetime import datetime

import cv2


class CameraScanner:
    """命令行摄像头扫描器：调用电脑摄像头拍摄图书背面（条码区域）。"""

    def __init__(self, camera_index: int = 0, output_dir: str = "scans"):
        self.camera_index = camera_index
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)
        self._cap = None

    def _open(self) -> None:
        self._cap = cv2.VideoCapture(self.camera_index)
        if not self._cap.isOpened():
            raise RuntimeError(f"无法打开摄像头 (index={self.camera_index})")

    def _close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def preview_and_capture(self, timeout_seconds: int = 60) -> str:
        """显示预览窗口，按空格拍照，按 q 取消。返回保存的图像路径。"""
        self._open()
        print("[扫描器] 预览已开启：将图书背面条码对准摄像头。")
        print("[扫描器] 按 [空格] 拍照保存，按 [q] 取消。")

        start = time.time()
        saved_path = ""
        try:
            while True:
                ok, frame = self._cap.read()
                if not ok:
                    raise RuntimeError("读取摄像头画面失败")

                cv2.imshow("Book Scanner (SPACE=shutter, Q=quit)", frame)
                key = cv2.waitKey(1) & 0xFF
                if key == ord(" "):
                    saved_path = self._save(frame)
                    print(f"[扫描器] 已保存: {saved_path}")
                    break
                if key == ord("q"):
                    print("[扫描器] 用户取消拍摄。")
                    break
                if time.time() - start > timeout_seconds:
                    print("[扫描器] 超时，自动关闭预览。")
                    break
        finally:
            cv2.destroyAllWindows()
            self._close()

        return saved_path

    def capture_once(self) -> str:
        """直接拍一张并保存，不预览。适合自动化流水线。"""
        self._open()
        try:
            ok, frame = self._cap.read()
            if not ok:
                raise RuntimeError("拍摄失败")
            path = self._save(frame)
            print(f"[扫描器] 已保存: {path}")
            return path
        finally:
            self._close()

    def _save(self, frame) -> str:
        filename = f"book_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.jpg"
        path = os.path.join(self.output_dir, filename)
        cv2.imwrite(path, frame)
        return path
