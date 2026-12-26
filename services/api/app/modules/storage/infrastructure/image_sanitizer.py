"""Pillow-backed fail-closed image sanitization pipeline with subprocess isolation (M004-2B-R1)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import struct
import sys
import warnings
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

from app.core.config import Settings
from app.modules.storage.domain.image_sanitizer import (
    ImageSanitizationError,
    SanitizedImageResult,
)
from app.modules.storage.domain.policies import (
    MAX_HEADER_INSPECTION_BYTES,
    detect_magic_content_type,
    sha256_hex_to_base64,
)

# Never accept truncated streams when decoding untrusted images.
ImageFile.LOAD_TRUNCATED_IMAGES = False

_MIME_TO_PIL_FORMAT: dict[str, str] = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}

_ALLOWED_CLEAN_INFO_KEYS: frozenset[str] = frozenset(
    {
        "jfif",
        "jfif_version",
        "jfif_unit",
        "jfif_density",
        "dpi",
        "progressive",
        "loop",
        "background",
        "timestamp",
        "duration",
    }
)

_EXIF_ORIENTATION_TAG = 0x0112
_EXIF_IFD_TAG = 0x8769
_GPS_IFD_TAG = 0x8825
_SUB_IFDS_TAG = 0x014A


@dataclass(frozen=True, slots=True)
class _EncodedCleanImage:
    sanitized_bytes: bytes
    sha256_hex: str
    sha256_b64: str
    width: int
    height: int


def _normalize_mode_for_format(img: Image.Image, *, target_format: str) -> Image.Image:
    """Return a clean RGB/RGBA image buffer without palette or CMYK surprises."""
    if target_format == "JPEG":
        if img.mode == "RGB":
            return img
        if img.mode in {"RGBA", "LA", "PA"}:
            rgba = img.convert("RGBA")
            try:
                canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                try:
                    composited = Image.alpha_composite(canvas, rgba)
                finally:
                    canvas.close()
                try:
                    return composited.convert("RGB")
                finally:
                    composited.close()
            finally:
                rgba.close()
        return img.convert("RGB")

    # PNG / WEBP
    has_transparency = img.mode in {"RGBA", "LA", "PA"} or (
        img.mode == "P" and "transparency" in img.info
    )
    if has_transparency:
        return img if img.mode == "RGBA" else img.convert("RGBA")
    return img if img.mode == "RGB" else img.convert("RGB")


def _verify_sanitized_output(
    sanitized_bytes: bytes,
    *,
    expected_mime: str,
    expected_pil_format: str,
    max_pixels: int,
    max_dimension: int,
) -> tuple[int, int]:
    """Re-open encoded output and verify pixel stream integrity and zero retained metadata."""
    if not sanitized_bytes:
        raise ImageSanitizationError(
            "IMAGE_METADATA_VERIFICATION_FAILED",
            "Encoded sanitized image output was empty.",
            permanent=True,
        )

    detected = detect_magic_content_type(sanitized_bytes[:MAX_HEADER_INSPECTION_BYTES])
    if detected != expected_mime:
        raise ImageSanitizationError(
            "IMAGE_METADATA_VERIFICATION_FAILED",
            "Sanitized output failed magic-byte container verification.",
            permanent=True,
        )

    verify_buf = io.BytesIO(sanitized_bytes)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            Image.MAX_IMAGE_PIXELS = max_pixels
            with Image.open(verify_buf, formats=(expected_pil_format,)) as out_img:
                if out_img.format != expected_pil_format:
                    raise ImageSanitizationError(
                        "IMAGE_METADATA_VERIFICATION_FAILED",
                        "Sanitized output format mismatched canonical container.",
                        permanent=True,
                    )
                width, height = out_img.size
                if (
                    width <= 0
                    or height <= 0
                    or width > max_dimension
                    or height > max_dimension
                    or (width * height) > max_pixels
                ):
                    raise ImageSanitizationError(
                        "IMAGE_METADATA_VERIFICATION_FAILED",
                        "Sanitized output dimensions exceeded policy limits.",
                        permanent=True,
                    )
                if getattr(out_img, "is_animated", False) or int(
                    getattr(out_img, "n_frames", 1)
                ) != 1:
                    raise ImageSanitizationError(
                        "IMAGE_METADATA_VERIFICATION_FAILED",
                        "Sanitized output unexpectedly contained multiple frames.",
                        permanent=True,
                    )

                out_img.load()

                exif = out_img.getexif()
                if (
                    len(exif) > 0
                    or len(exif.get_ifd(_EXIF_IFD_TAG)) > 0
                    or len(exif.get_ifd(_GPS_IFD_TAG)) > 0
                    or len(exif.get_ifd(_SUB_IFDS_TAG)) > 0
                ):
                    raise ImageSanitizationError(
                        "IMAGE_METADATA_VERIFICATION_FAILED",
                        "Sanitized output still retained EXIF or GPS IFD metadata.",
                        permanent=True,
                    )

                png_text = getattr(out_img, "text", None)
                if isinstance(png_text, dict) and len(png_text) > 0:
                    raise ImageSanitizationError(
                        "IMAGE_METADATA_VERIFICATION_FAILED",
                        "Sanitized PNG output still retained textual metadata chunks.",
                        permanent=True,
                    )

                unexpected_info = {
                    str(k).lower()
                    for k in out_img.info
                    if str(k).lower() not in _ALLOWED_CLEAN_INFO_KEYS
                }
                if unexpected_info:
                    raise ImageSanitizationError(
                        "IMAGE_METADATA_VERIFICATION_FAILED",
                        "Sanitized image output contained disallowed metadata keys.",
                        permanent=True,
                    )

                if expected_pil_format == "JPEG":
                    applist = getattr(out_img, "applist", []) or []
                    for marker, _segment in applist:
                        if marker != "APP0":
                            raise ImageSanitizationError(
                                "IMAGE_METADATA_VERIFICATION_FAILED",
                                "Sanitized JPEG retained disallowed APP/COM marker segment.",
                                permanent=True,
                            )

                return width, height
    except ImageSanitizationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImageSanitizationError(
            "IMAGE_DECOMPRESSION_BOMB",
            "Sanitized output exceeded decompression bomb pixel policy.",
            permanent=True,
        ) from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise ImageSanitizationError(
            "IMAGE_METADATA_VERIFICATION_FAILED",
            "Sanitized image output could not pass decode verification.",
            permanent=True,
        ) from None
    finally:
        verify_buf.close()


def _sanitize_image_sync(
    data: bytes,
    *,
    expected_content_type: str,
    max_size_bytes: int,
    max_pixels: int,
    max_dimension: int,
) -> _EncodedCleanImage:
    """Decode, validate, transpose, strip metadata, re-encode, and verify bytes.

    Releases each intermediate image/buffer immediately before allocating the next stage
    to avoid concurrent full-frame raster amplification.
    """
    if not data:
        raise ImageSanitizationError(
            "IMAGE_MALFORMED",
            "Uploaded image payload is empty.",
            permanent=True,
        )
    if len(data) > max_size_bytes:
        raise ImageSanitizationError(
            "IMAGE_SIZE_EXCEEDED",
            "Uploaded image exceeds maximum compressed size policy.",
            permanent=True,
        )

    normalized_mime = expected_content_type.strip().lower()
    target_format = _MIME_TO_PIL_FORMAT.get(normalized_mime)
    if target_format is None:
        raise ImageSanitizationError(
            "UNSUPPORTED_IMAGE_FORMAT",
            "Image format is outside supported sanitization formats.",
            permanent=True,
        )

    detected_mime = detect_magic_content_type(data[:MAX_HEADER_INSPECTION_BYTES])
    if detected_mime != normalized_mime:
        raise ImageSanitizationError(
            "IMAGE_MIME_MISMATCH",
            "Uploaded image bytes do not match declared/verified image format.",
            permanent=True,
        )

    in_buf = io.BytesIO(data)
    out_buf = io.BytesIO()
    opened: Image.Image | None = None
    transposed: Image.Image | None = None
    normalized_img: Image.Image | None = None
    clean_img: Image.Image | None = None
    raw_pixels: bytes | None = None

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            Image.MAX_IMAGE_PIXELS = max_pixels
            opened = Image.open(in_buf, formats=(target_format,))
            if opened.format != target_format:
                raise ImageSanitizationError(
                    "IMAGE_MIME_MISMATCH",
                    "Decoded container format mismatched verified image MIME type.",
                    permanent=True,
                )

            width, height = opened.size
            if width <= 0 or height <= 0 or width > max_dimension or height > max_dimension:
                raise ImageSanitizationError(
                    "IMAGE_DIMENSIONS_INVALID",
                    "Image header dimensions fall outside approved pixel bounds.",
                    permanent=True,
                )
            if (width * height) > max_pixels:
                raise ImageSanitizationError(
                    "IMAGE_DECOMPRESSION_BOMB",
                    "Image pixel count exceeds maximum allowed pixel policy.",
                    permanent=True,
                )
            if getattr(opened, "is_animated", False) or int(getattr(opened, "n_frames", 1)) != 1:
                raise ImageSanitizationError(
                    "IMAGE_MULTIFRAME_FORBIDDEN",
                    "Animated or multi-frame image uploads are prohibited.",
                    permanent=True,
                )

            # Force strict full decode before transposition (rejects truncated/corrupt payloads).
            opened.load()
            in_buf.close()

            orientation = opened.getexif().get(_EXIF_ORIENTATION_TAG, 1)
            if orientation in {2, 3, 4, 5, 6, 7, 8}:
                transposed = ImageOps.exif_transpose(opened)
                if transposed is not opened:
                    opened.close()
                    opened = None
            else:
                transposed = opened
                opened = None

            t_w, t_h = transposed.size
            if (
                t_w <= 0
                or t_h <= 0
                or t_w > max_dimension
                or t_h > max_dimension
                or (t_w * t_h) > max_pixels
            ):
                raise ImageSanitizationError(
                    "IMAGE_DECOMPRESSION_BOMB",
                    "Transposed image dimensions exceed maximum allowed pixel policy.",
                    permanent=True,
                )

            normalized_img = _normalize_mode_for_format(transposed, target_format=target_format)
            if normalized_img is not transposed:
                transposed.close()
            transposed = None

            p_mode = normalized_img.mode
            p_size = normalized_img.size
            raw_pixels = normalized_img.tobytes()
            normalized_img.close()
            normalized_img = None

            clean_img = Image.frombytes(p_mode, p_size, raw_pixels)
            del raw_pixels
            raw_pixels = None

            if target_format == "JPEG":
                clean_img.save(out_buf, format="JPEG", quality=90, optimize=True)
            elif target_format == "PNG":
                clean_img.save(out_buf, format="PNG", optimize=True)
            else:
                clean_img.save(out_buf, format="WEBP", quality=90, method=4)

            clean_img.close()
            clean_img = None

        sanitized_bytes = out_buf.getvalue()
        out_buf.close()
        if not sanitized_bytes or len(sanitized_bytes) > max_size_bytes:
            raise ImageSanitizationError(
                "IMAGE_SIZE_EXCEEDED",
                "Sanitized image exceeded category maximum compressed size limit.",
                permanent=True,
            )

        out_w, out_h = _verify_sanitized_output(
            sanitized_bytes,
            expected_mime=normalized_mime,
            expected_pil_format=target_format,
            max_pixels=max_pixels,
            max_dimension=max_dimension,
        )
        sha256_hex = hashlib.sha256(sanitized_bytes).hexdigest()
        return _EncodedCleanImage(
            sanitized_bytes=sanitized_bytes,
            sha256_hex=sha256_hex,
            sha256_b64=sha256_hex_to_base64(sha256_hex),
            width=out_w,
            height=out_h,
        )
    except ImageSanitizationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImageSanitizationError(
            "IMAGE_DECOMPRESSION_BOMB",
            "Image triggered decompression bomb protection limits.",
            permanent=True,
        ) from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, MemoryError):
        raise ImageSanitizationError(
            "IMAGE_MALFORMED",
            "Uploaded image stream is malformed, truncated, or corrupted.",
            permanent=True,
        ) from None
    finally:
        del raw_pixels
        for obj in (clean_img, normalized_img, transposed, opened):
            if obj is not None:
                with contextlib.suppress(Exception):
                    obj.close()
        if not in_buf.closed:
            in_buf.close()
        out_buf.close()


def _pack_frame(header: dict[str, Any], payload: bytes = b"") -> bytes:
    header_bytes = json.dumps(header, separators=(",", ":")).encode()
    return struct.pack("!I", len(header_bytes)) + header_bytes + payload


def _unpack_frame(blob: bytes) -> tuple[dict[str, Any], bytes]:
    if len(blob) < 4:
        raise ValueError("Truncated subprocess frame header.")
    header_len = struct.unpack("!I", blob[:4])[0]
    if 4 + header_len > len(blob):
        raise ValueError("Truncated subprocess JSON payload.")
    header = json.loads(blob[4 : 4 + header_len].decode())
    if not isinstance(header, dict):
        raise ValueError("Subprocess header must decode to JSON object.")
    return header, blob[4 + header_len :]


def _run_subprocess_entrypoint() -> int:
    """Isolated CLI worker entrypoint executing inside child Python process."""
    try:
        raw_stdin = sys.stdin.buffer.read()
        meta, image_bytes = _unpack_frame(raw_stdin)
        del raw_stdin
        encoded = _sanitize_image_sync(
            image_bytes,
            expected_content_type=str(meta["expected_content_type"]),
            max_size_bytes=int(meta["max_size_bytes"]),
            max_pixels=int(meta["max_pixels"]),
            max_dimension=int(meta["max_dimension"]),
        )
        del image_bytes
        frame = _pack_frame(
            {
                "ok": True,
                "sha256_hex": encoded.sha256_hex,
                "sha256_b64": encoded.sha256_b64,
                "width": encoded.width,
                "height": encoded.height,
            },
            encoded.sanitized_bytes,
        )
        sys.stdout.buffer.write(frame)
        sys.stdout.buffer.flush()
        return 0
    except ImageSanitizationError as exc:
        err_frame = _pack_frame(
            {
                "ok": False,
                "error_code": exc.error_code,
                "safe_summary": exc.safe_summary,
                "permanent": exc.permanent,
            }
        )
        sys.stdout.buffer.write(err_frame)
        sys.stdout.buffer.flush()
        return 2
    except Exception:  # noqa: BLE001
        err_frame = _pack_frame(
            {
                "ok": False,
                "error_code": "IMAGE_MALFORMED",
                "safe_summary": "Image decoder subprocess failed on malformed input.",
                "permanent": True,
            }
        )
        sys.stdout.buffer.write(err_frame)
        sys.stdout.buffer.flush()
        return 2


class PillowImageSanitizer:
    """Process-isolated, bounded-concurrency Pillow image sanitizer (M004-2B-R1)."""

    def __init__(
        self,
        *,
        concurrency: int = 1,
        max_pixels: int = 16_000_000,
        max_dimension: int = 8_192,
        timeout_seconds: float = 20.0,
        use_subprocess: bool = True,
    ) -> None:
        self._semaphore = asyncio.Semaphore(max(1, concurrency))
        self._max_pixels = max_pixels
        self._max_dimension = max_dimension
        self._timeout_seconds = timeout_seconds
        self._use_subprocess = use_subprocess

    async def _terminate_subprocess(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        wait_task = asyncio.ensure_future(proc.wait())
        re_cancelled = False
        while not wait_task.done():
            try:
                await asyncio.shield(wait_task)
            except asyncio.CancelledError:
                re_cancelled = True
        if re_cancelled:
            raise asyncio.CancelledError

    async def _sanitize_in_subprocess(
        self,
        data: bytes,
        *,
        expected_content_type: str,
        max_size_bytes: int,
    ) -> _EncodedCleanImage:
        stdin_blob = _pack_frame(
            {
                "expected_content_type": expected_content_type,
                "max_size_bytes": max_size_bytes,
                "max_pixels": self._max_pixels,
                "max_dimension": self._max_dimension,
            },
            data,
        )
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.modules.storage.infrastructure.image_sanitizer",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_bytes, _stderr_bytes = await asyncio.wait_for(
                proc.communicate(stdin_blob),
                timeout=self._timeout_seconds,
            )
        except TimeoutError:
            await self._terminate_subprocess(proc)
            raise ImageSanitizationError(
                "IMAGE_SANITIZE_TIMEOUT",
                "Image sanitization exceeded worker processing timeout.",
                permanent=False,
            ) from None
        except BaseException:
            await self._terminate_subprocess(proc)
            raise

        if proc.returncode not in {0, 2}:
            raise ImageSanitizationError(
                "IMAGE_DECODER_CRASHED",
                "Isolated image decoder process terminated abnormally.",
                permanent=True,
            )

        try:
            res_meta, sanitized_bytes = _unpack_frame(stdout_bytes)
        except ValueError:
            raise ImageSanitizationError(
                "IMAGE_DECODER_CRASHED",
                "Isolated image decoder returned unreadable response.",
                permanent=True,
            ) from None

        if not res_meta.get("ok"):
            raise ImageSanitizationError(
                str(res_meta.get("error_code", "IMAGE_MALFORMED")),
                str(res_meta.get("safe_summary", "Image sanitization failed.")),
                permanent=bool(res_meta.get("permanent", True)),
            )

        if not sanitized_bytes or len(sanitized_bytes) > max_size_bytes:
            raise ImageSanitizationError(
                "IMAGE_SIZE_EXCEEDED",
                "Sanitized image exceeded category maximum compressed size limit.",
                permanent=True,
            )

        sha256_hex = hashlib.sha256(sanitized_bytes).hexdigest()
        return _EncodedCleanImage(
            sanitized_bytes=sanitized_bytes,
            sha256_hex=sha256_hex,
            sha256_b64=sha256_hex_to_base64(sha256_hex),
            width=int(res_meta["width"]),
            height=int(res_meta["height"]),
        )

    async def sanitize(
        self,
        data: bytes,
        *,
        expected_content_type: str,
        max_size_bytes: int,
    ) -> SanitizedImageResult:
        """Execute bounded metadata-stripping image re-encoding under concurrency semaphore."""
        async with self._semaphore:
            if self._use_subprocess:
                encoded = await self._sanitize_in_subprocess(
                    data,
                    expected_content_type=expected_content_type,
                    max_size_bytes=max_size_bytes,
                )
            else:
                try:
                    encoded = await asyncio.wait_for(
                        asyncio.to_thread(
                            _sanitize_image_sync,
                            data,
                            expected_content_type=expected_content_type,
                            max_size_bytes=max_size_bytes,
                            max_pixels=self._max_pixels,
                            max_dimension=self._max_dimension,
                        ),
                        timeout=self._timeout_seconds,
                    )
                except TimeoutError:
                    raise ImageSanitizationError(
                        "IMAGE_SANITIZE_TIMEOUT",
                        "Image sanitization exceeded worker processing timeout.",
                        permanent=False,
                    ) from None

        normalized_mime = expected_content_type.strip().lower()
        return SanitizedImageResult(
            data=encoded.sanitized_bytes,
            content_type=normalized_mime,
            sha256_hex=encoded.sha256_hex,
            sha256_b64=encoded.sha256_b64,
            size_bytes=len(encoded.sanitized_bytes),
            width=encoded.width,
            height=encoded.height,
            verified_clean_metadata=True,
        )


def build_image_sanitizer(settings: Settings) -> PillowImageSanitizer:
    """Construct production-configured PillowImageSanitizer from Settings."""
    return PillowImageSanitizer(
        concurrency=settings.image_sanitize_concurrency,
        max_pixels=settings.image_max_pixels,
        max_dimension=settings.image_max_dimension,
        timeout_seconds=settings.image_sanitize_timeout_seconds,
        use_subprocess=True,
    )


if __name__ == "__main__":  # pragma: no cover - subprocess entrypoint
    raise SystemExit(_run_subprocess_entrypoint())
