"""只保存重编码的头像，原图、文件名和 EXIF 均不入库。"""
import threading
from io import BytesIO

from PIL import Image, ImageOps

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
_decode = threading.BoundedSemaphore(1)


def thumbnail(raw: bytes) -> bytes:
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("请选择不超过 5 MB 的图片")
    with _decode:
        try:
            with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as source:
                if source.width * source.height > MAX_PIXELS or max(source.size) > 8192:
                    raise ValueError("图片尺寸过大，请先缩小至 1600 万像素以内，单边最多 8192 像素")
                if getattr(source, "is_animated", False):
                    raise ValueError("请选择静态图片")
                # 先缩小再处理方向和透明通道。新画布不继承任何原图元数据。
                source.thumbnail((1024, 1024))
                picture = ImageOps.exif_transpose(source).convert("RGBA")
                square = ImageOps.fit(picture, (256, 256), method=Image.Resampling.LANCZOS)
                canvas = Image.new("RGB", square.size, "#f4f7f2")
                canvas.paste(square, mask=square.getchannel("A"))
                result = BytesIO()
                canvas.save(result, format="JPEG", quality=88, optimize=True)
                return result.getvalue()
        except (OSError, SyntaxError, Image.DecompressionBombError, OverflowError) as exc:
            raise ValueError("无法读取图片，请使用 JPG、PNG 或 WebP") from exc
