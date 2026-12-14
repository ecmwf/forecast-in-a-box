# NOTE we install this runtime along with the main plugin because it has no external dependencies, and the whole testing is a single venv anyway
import pathlib
import struct
import time
import zlib


def source_42() -> int:
    return 42


def source_sleep(text: str, duration: float) -> str:
    time.sleep(duration)
    return text


DEFAULT_TEXT = "Hic Sunt Leones"


def source_text(text: str | None) -> str:
    """Return the given text, imputing the default when an explicit null was configured."""
    if text is None:
        return DEFAULT_TEXT
    return text


def transform_increment(a: int, amount: int) -> int:
    return a + amount


def product_join(a: int, b: int) -> int:
    return a + b


def source_filesize(path: str) -> str:
    return str(pathlib.Path(path).stat().st_size)


def sink_file(data: object, fname: str) -> bytes:
    p = pathlib.Path(fname)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(data))
    return f"file://{p.absolute()}".encode("ascii")


def sink_filetree(data: object, path_root: str, depth: int) -> bytes:
    """Write the input as content of a single file at `{path_root}/d1/.../d{depth}/file`, return the root path."""
    root = pathlib.Path(path_root)
    leaf_dir = root.joinpath(*(f"d{i}" for i in range(1, depth + 1)))
    leaf_dir.mkdir(parents=True, exist_ok=True)
    (leaf_dir / "file").write_text(str(data))
    return str(root.absolute()).encode("ascii")


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    payload = chunk_type + data
    return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)


def sink_image(data: int, idx: int = 0) -> bytes:
    """Generate a 64x64 grayscale PNG image filled with `data + idx * 10` (mod 256)."""
    pixel = (data + idx * 10) % 256
    width = height = 64

    signature = b"\x89PNG\r\n\x1a\n"

    ihdr_data = struct.pack(">II", width, height) + bytes([8, 0, 0, 0, 0])
    ihdr = _png_chunk(b"IHDR", ihdr_data)

    row = bytes([0]) + bytes([pixel] * width)  # filter byte 0 + pixels
    raw_scanlines = row * height
    idat = _png_chunk(b"IDAT", zlib.compress(raw_scanlines))

    iend = _png_chunk(b"IEND", b"")

    return signature + ihdr + idat + iend
