"""Harvest FISHAO wiki fish PNGs locally and build offline ``FMD3`` descriptors.

The raw PNGs stay strictly in a gitignored cache directory (``local_data/`` by
default).  Only the compact little-endian ``FMD3`` binary descriptor table is
intended to be committed for offline HUD icon matching.

Both reference sprites and shop queries are measured inside the same *fixed*
icon frame (32×12 cells, aspect ratio preserved, no tight crop/stretch), see
``hud_rs/src/shop/segment.rs`` and ``hud_rs/src/shop/icon_matcher.rs``.

Example usage:

    python3 scripts/capture_fish_icons.py
    python3 scripts/capture_fish_icons.py --rebuild-only
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import struct
import sys
import tempfile
import time
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image

ROOT: Path = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    # ``python3 scripts/capture_fish_icons.py`` puts scripts/ first on sys.path,
    # so the application package next to it would not be importable otherwise.
    sys.path.insert(0, str(ROOT))

# The sys.path fix above must run before importing fishao_market.
from fishao_market.sources import BROWSER_HEADERS

ICON_URL_TEMPLATE: str = "https://www.fishao.net/images/fish/{fish_id}.png"
DEFAULT_SEED: Path = Path("fishao_market/seed.json")
DEFAULT_CACHE_DIR: Path = Path("local_data/fish_icons")
DEFAULT_OUTPUT: Path = Path("fishao_market/fish_icon_descriptors.bin")
DEFAULT_DELAY: float = 0.30
ETAGS_FILENAME: str = "etags.json"

MAX_ICON_BYTES: int = 4 * 1024 * 1024
PNG_MAGIC: bytes = b"\x89PNG\r\n\x1a\n"
ALPHA_THRESHOLD: int = 64

MAGIC: bytes = b"FMD3"
VERSION: int = 3
HEADER_STRUCT: struct.Struct = struct.Struct("<4sHHI4s")
# fish_id, src_aspect_milli, flags, reserved, occ_32x12, lab_32x12, joint_ab, hist_l
RECORD_STRUCT: struct.Struct = struct.Struct("<HHHH384s1152s48s8s")
RECORD_SIZE: int = 1600
HEADER_SIZE: int = 16

GRID_W: int = 32
GRID_H: int = 12
GRID_CELLS: int = GRID_W * GRID_H
JOINT_AB_BINS: int = 48  # 6 a* bins × 8 b* bins
HIST_L_BINS: int = 8

# D65 reference white point and CIE L*a*b* threshold constant.
_XN: float = 0.95047
_YN: float = 1.00000
_ZN: float = 1.08883
_DELTA: float = 6.0 / 29.0
_DELTA_CUBED: float = _DELTA ** 3
_INV_3_DELTA_SQ: float = 1.0 / (3.0 * _DELTA * _DELTA)
_LAB_OFFSET: float = 4.0 / 29.0

# Precomputed IEC 61966-2-1 sRGB-to-linear lookup for 0..255 channel bytes.
_SRGB_TO_LIN: tuple[float, ...] = tuple(
    (c / 255.0) / 12.92 if (c / 255.0) <= 0.04045 else (((c / 255.0) + 0.055) / 1.055) ** 2.4
    for c in range(256)
)

FetchStatus: TypeAlias = Literal["downloaded", "not_modified", "not_found"]


class HarvestAbortError(RuntimeError):
    """Fatal fetch or validation failure that aborts without overwriting output."""


@dataclass(frozen=True)
class FishIconDescriptor:
    """One ``FMD3`` fish icon descriptor record (1600 bytes packed)."""

    fish_id: int
    src_aspect_milli: int
    occ_32x12: bytes
    lab_32x12: bytes
    joint_ab: bytes
    hist_l: bytes
    flags: int = 0
    reserved: int = 0


@dataclass(frozen=True)
class FetchOutcome:
    """Result of one polite conditional GET for a single fish PNG."""

    status: FetchStatus
    data: bytes | None = None
    etag: str | None = None


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def _lab_f(t: float) -> float:
    if t > _DELTA_CUBED:
        return float(t ** (1.0 / 3.0))
    return t * _INV_3_DELTA_SQ + _LAB_OFFSET


def srgb_to_lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """Convert 8-bit sRGB channels to CIELAB D65 (IEC 61966-2-1)."""
    rl = _SRGB_TO_LIN[r]
    gl = _SRGB_TO_LIN[g]
    bl = _SRGB_TO_LIN[b]
    x = 0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl
    y = 0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl
    z = 0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl
    fx = _lab_f(x / _XN)
    fy = _lab_f(y / _YN)
    fz = _lab_f(z / _ZN)
    l_val = 116.0 * fy - 16.0
    a_val = 500.0 * (fx - fy)
    b_val = 200.0 * (fy - fz)
    return l_val, a_val, b_val


def quantize_lab(l_val: float, a_val: float, b_val: float) -> tuple[int, int, int]:
    """Quantize CIELAB floats into ``[L_u8, a_u8, b_u8]`` bytes."""
    l_u8 = int(round(_clamp(l_val, 0.0, 100.0) * 2.55))
    a_u8 = int(round(_clamp(a_val + 128.0, 0.0, 255.0)))
    b_u8 = int(round(_clamp(b_val + 128.0, 0.0, 255.0)))
    return l_u8, a_u8, b_u8


def _pool_grid(
    tight_w: int,
    tight_h: int,
    weights: list[float],
    lab_l: list[float],
    lab_a: list[float],
    lab_b: list[float],
    gw: int,
    gh: int,
) -> tuple[bytes, bytes]:
    """Area-average weighted CIELAB onto a ``gw x gh`` grid."""
    occ_out = bytearray(gw * gh)
    lab_out = bytearray(gw * gh * 3)
    for cy in range(gh):
        y0 = int(cy * tight_h / gh)
        y1 = max(y0 + 1, int((cy + 1) * tight_h / gh))
        if y1 > tight_h:
            y1 = tight_h
        for cx in range(gw):
            x0 = int(cx * tight_w / gw)
            x1 = max(x0 + 1, int((cx + 1) * tight_w / gw))
            if x1 > tight_w:
                x1 = tight_w
            w_sum = 0.0
            l_sum = 0.0
            a_sum = 0.0
            b_sum = 0.0
            count = 0
            for y in range(y0, y1):
                row_offset = y * tight_w
                for x in range(x0, x1):
                    idx = row_offset + x
                    count += 1
                    w = weights[idx]
                    if w > 0.0:
                        w_sum += w
                        l_sum += w * lab_l[idx]
                        a_sum += w * lab_a[idx]
                        b_sum += w * lab_b[idx]
            cell_idx = cy * gw + cx
            occ = w_sum / count if count > 0 else 0.0
            occ_out[cell_idx] = int(round(_clamp(occ, 0.0, 1.0) * 255.0))
            lab_idx = cell_idx * 3
            if w_sum > 0.0:
                l_u8, a_u8, b_u8 = quantize_lab(l_sum / w_sum, a_sum / w_sum, b_sum / w_sum)
                lab_out[lab_idx] = l_u8
                lab_out[lab_idx + 1] = a_u8
                lab_out[lab_idx + 2] = b_u8
            else:
                lab_out[lab_idx] = 0
                lab_out[lab_idx + 1] = 128
                lab_out[lab_idx + 2] = 128
    return bytes(occ_out), bytes(lab_out)


def compute_descriptor(fish_id: int, image: Image.Image) -> FishIconDescriptor:
    """Compute one ``FMD3`` reference descriptor from an RGBA sprite.

    The tight sprite is fitted into the fixed 32×12 frame with its aspect ratio
    preserved and centred — the same framing the game uses inside a shop row.
    """
    if not 0 <= fish_id <= 65535:
        raise ValueError(f"fish_id out of u16 range: {fish_id}")
    rgba = image.convert("RGBA")
    width, height = rgba.size
    raw_pixels = list(rgba.tobytes())

    x0 = width
    y0 = height
    x1 = -1
    y1 = -1
    for y in range(height):
        row_base = y * width * 4
        for x in range(width):
            if raw_pixels[row_base + x * 4 + 3] > ALPHA_THRESHOLD:
                if x < x0:
                    x0 = x
                if x > x1:
                    x1 = x
                if y < y0:
                    y0 = y
                if y > y1:
                    y1 = y

    if x1 < x0 or y1 < y0:
        raise ValueError(f"Fish {fish_id} image has no foreground pixels (alpha > {ALPHA_THRESHOLD}).")

    tight_w = x1 - x0 + 1
    tight_h = y1 - y0 + 1
    aspect = tight_w / tight_h
    src_aspect_milli = max(1, min(65535, int(round(aspect * 1000.0))))
    frame_aspect = GRID_W / GRID_H
    if aspect >= frame_aspect:
        sub_w = GRID_W
        sub_h = max(1, int(round(GRID_W / aspect)))
    else:
        sub_w = max(1, int(round(GRID_H * aspect)))
        sub_h = GRID_H
    ox = (GRID_W - sub_w) // 2
    oy = (GRID_H - sub_h) // 2

    pixel_count = tight_w * tight_h
    weights: list[float] = [0.0] * pixel_count
    lab_l: list[float] = [0.0] * pixel_count
    lab_a: list[float] = [0.0] * pixel_count
    lab_b: list[float] = [0.0] * pixel_count

    joint = [0.0] * JOINT_AB_BINS
    hist_l = [0.0] * HIST_L_BINS
    total_w = 0.0
    lab_cache: dict[int, tuple[float, float, float]] = {}

    for ty in range(tight_h):
        src_row = (y0 + ty) * width * 4
        dst_row = ty * tight_w
        for tx in range(tight_w):
            p = src_row + (x0 + tx) * 4
            alpha = raw_pixels[p + 3]
            if alpha <= ALPHA_THRESHOLD:
                continue
            r = raw_pixels[p]
            g = raw_pixels[p + 1]
            b = raw_pixels[p + 2]
            key = (r << 16) | (g << 8) | b
            lab = lab_cache.get(key)
            if lab is None:
                lab = srgb_to_lab(r, g, b)
                lab_cache[key] = lab
            l_val, a_val, b_val = lab
            w = alpha / 255.0
            idx = dst_row + tx
            weights[idx] = w
            lab_l[idx] = l_val
            lab_a[idx] = a_val
            lab_b[idx] = b_val

            ia = min(5, max(0, int((a_val - (-86.0)) / (184.0 / 6.0))))
            ib = min(7, max(0, int((b_val - (-108.0)) / (203.0 / 8.0))))
            joint[ib * 6 + ia] += w
            bin_l = min(7, max(0, int((l_val - 0.0) / (100.0 / 8.0))))
            hist_l[bin_l] += w
            total_w += w

    sub_occ, sub_lab = _pool_grid(tight_w, tight_h, weights, lab_l, lab_a, lab_b, sub_w, sub_h)

    occ = bytearray(GRID_CELLS)
    lab_full = bytearray(GRID_CELLS * 3)
    for cy in range(GRID_H):
        for cx in range(GRID_W):
            lab_full[(cy * GRID_W + cx) * 3 + 1] = 128
            lab_full[(cy * GRID_W + cx) * 3 + 2] = 128
    for cy in range(sub_h):
        for cx in range(sub_w):
            src = cy * sub_w + cx
            dst = (oy + cy) * GRID_W + ox + cx
            occ[dst] = sub_occ[src]
            lab_full[dst * 3 : dst * 3 + 3] = sub_lab[src * 3 : src * 3 + 3]

    joint_out = bytearray(JOINT_AB_BINS)
    hist_out = bytearray(HIST_L_BINS)
    if total_w > 0.0:
        for i, value in enumerate(joint):
            joint_out[i] = int(round(_clamp(value / total_w, 0.0, 1.0) * 255.0))
        for i, value in enumerate(hist_l):
            hist_out[i] = int(round(_clamp(value / total_w, 0.0, 1.0) * 255.0))

    return FishIconDescriptor(
        fish_id=fish_id,
        src_aspect_milli=src_aspect_milli,
        occ_32x12=bytes(occ),
        lab_32x12=bytes(lab_full),
        joint_ab=bytes(joint_out),
        hist_l=bytes(hist_out),
    )


def compute_descriptor_from_png(fish_id: int, png_path: Path) -> FishIconDescriptor:
    """Load one PNG file from disk and compute its ``FMD3`` descriptor."""
    with Image.open(png_path) as image:
        return compute_descriptor(fish_id, image)


def pack_fmd3(records: Sequence[FishIconDescriptor]) -> bytes:
    """Pack descriptor records into a little-endian ``FMD3`` binary blob."""
    if len(records) > 65535:
        raise ValueError("Record count exceeds u16 range")
    ordered = sorted(records, key=lambda rec: rec.fish_id)
    prev_id = -1
    buf = bytearray()
    buf.extend(HEADER_STRUCT.pack(MAGIC, VERSION, len(ordered), 0, b"\x00\x00\x00\x00"))
    for rec in ordered:
        if rec.fish_id == prev_id:
            raise ValueError(f"Duplicate fish_id in FMD3 output: {rec.fish_id}")
        if not 0 <= rec.fish_id <= 65535:
            raise ValueError(f"fish_id out of u16 range: {rec.fish_id}")
        if not 1 <= rec.src_aspect_milli <= 65535:
            raise ValueError(
                f"src_aspect_milli out of range for fish {rec.fish_id}: {rec.src_aspect_milli}"
            )
        if len(rec.occ_32x12) != GRID_CELLS:
            raise ValueError(f"Invalid occ_32x12 length for fish {rec.fish_id}: {len(rec.occ_32x12)}")
        if len(rec.lab_32x12) != GRID_CELLS * 3:
            raise ValueError(f"Invalid lab_32x12 length for fish {rec.fish_id}: {len(rec.lab_32x12)}")
        if len(rec.joint_ab) != JOINT_AB_BINS:
            raise ValueError(f"Invalid joint_ab length for fish {rec.fish_id}: {len(rec.joint_ab)}")
        if len(rec.hist_l) != HIST_L_BINS:
            raise ValueError(f"Invalid hist_l length for fish {rec.fish_id}: {len(rec.hist_l)}")
        prev_id = rec.fish_id
        buf.extend(
            RECORD_STRUCT.pack(
                rec.fish_id,
                rec.src_aspect_milli,
                rec.flags,
                rec.reserved,
                rec.occ_32x12,
                rec.lab_32x12,
                rec.joint_ab,
                rec.hist_l,
            )
        )
    return bytes(buf)


def unpack_fmd3(data: bytes) -> list[FishIconDescriptor]:
    """Validate and unpack a little-endian ``FMD3`` binary blob."""
    if len(data) < HEADER_SIZE:
        raise ValueError(f"FMD3 data too short: {len(data)} bytes")
    magic, version, count, flags, reserved = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC:
        raise ValueError(f"Invalid FMD3 magic: {magic!r}")
    if version != VERSION:
        raise ValueError(f"Unsupported FMD3 version: {version}")
    if flags != 0 or reserved != b"\x00\x00\x00\x00":
        raise ValueError(f"Unexpected FMD3 header flags/reserved: {flags}, {reserved!r}")
    expected_size = HEADER_SIZE + count * RECORD_SIZE
    if len(data) != expected_size:
        raise ValueError(f"Unexpected FMD3 size: got {len(data)}, expected {expected_size}")
    records: list[FishIconDescriptor] = []
    prev_id = -1
    for idx in range(count):
        offset = HEADER_SIZE + idx * RECORD_SIZE
        (
            fish_id,
            src_aspect_milli,
            rec_flags,
            rec_reserved,
            occ_32x12,
            lab_32x12,
            joint_ab,
            hist_l,
        ) = RECORD_STRUCT.unpack_from(data, offset)
        if fish_id <= prev_id:
            raise ValueError(f"FMD3 records are not strictly ascending at index {idx}: {fish_id}")
        if not 1 <= src_aspect_milli <= 65535:
            raise ValueError(f"Invalid src_aspect_milli for fish {fish_id}: {src_aspect_milli}")
        prev_id = fish_id
        records.append(
            FishIconDescriptor(
                fish_id=fish_id,
                src_aspect_milli=src_aspect_milli,
                occ_32x12=occ_32x12,
                lab_32x12=lab_32x12,
                joint_ab=joint_ab,
                hist_l=hist_l,
                flags=rec_flags,
                reserved=rec_reserved,
            )
        )
    return records


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def load_seed_fish_ids(seed_path: Path) -> list[int]:
    """Read sorted unique fish IDs from ``seed.json``."""
    raw = json.loads(seed_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("catalog"), list):
        raise ValueError(f"Invalid seed catalog format in {seed_path}")
    ids: set[int] = set()
    for row in raw["catalog"]:
        if not isinstance(row, list) or not row or type(row[0]) is not int:
            raise ValueError(f"Invalid catalog row in {seed_path}: {row!r}")
        fish_id = row[0]
        if not 0 < fish_id <= 65535:
            raise ValueError(f"Fish ID out of u16 range in {seed_path}: {fish_id}")
        ids.add(fish_id)
    return sorted(ids)


def _load_etags(cache_dir: Path) -> dict[str, str]:
    path = cache_dir / ETAGS_FILENAME
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}


def _save_etags(cache_dir: Path, etags: dict[str, str]) -> None:
    payload = (json.dumps(dict(sorted(etags.items())), indent=1, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_bytes(cache_dir / ETAGS_FILENAME, payload)


def fetch_icon(
    fish_id: int,
    existing_path: Path,
    etag: str | None,
    *,
    timeout: float = 20.0,
) -> FetchOutcome:
    """Perform one polite conditional GET for a fish PNG without retrying."""
    url = ICON_URL_TEMPLATE.format(fish_id=fish_id)
    headers = dict(BROWSER_HEADERS)
    headers["Accept"] = "image/png,image/*;q=0.9,*/*;q=0.1"
    if etag and existing_path.is_file():
        headers["If-None-Match"] = etag

    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            cf_mitigated = response.headers.get("cf-mitigated", "").strip().lower()
            if cf_mitigated:
                raise HarvestAbortError(
                    f"Cloudflare challenge ({cf_mitigated}) for fish {fish_id}; aborting immediately."
                )
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "image/png":
                raise HarvestAbortError(
                    f"Unexpected Content-Type {content_type!r} for fish {fish_id}; aborting."
                )
            body = response.read(MAX_ICON_BYTES + 1)
            if len(body) > MAX_ICON_BYTES:
                raise HarvestAbortError(f"Fish {fish_id} exceeds {MAX_ICON_BYTES} byte limit.")
            encoding = response.headers.get("Content-Encoding", "").strip().lower()
            if encoding == "gzip":
                with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
                    body = stream.read(MAX_ICON_BYTES + 1)
                if len(body) > MAX_ICON_BYTES:
                    raise HarvestAbortError(
                        f"Decompressed fish {fish_id} exceeds {MAX_ICON_BYTES} byte limit."
                    )
            elif encoding not in ("", "identity"):
                raise HarvestAbortError(
                    f"Unsupported Content-Encoding {encoding!r} for fish {fish_id}."
                )
            if not body.startswith(PNG_MAGIC):
                raise HarvestAbortError(f"Invalid PNG magic bytes for fish {fish_id}; aborting.")
            new_etag = response.headers.get("ETag")
            return FetchOutcome(
                status="downloaded",
                data=body,
                etag=new_etag.strip() if new_etag else None,
            )
    except HTTPError as exc:
        code = exc.code
        cf_mitigated = exc.headers.get("cf-mitigated", "").strip().lower() if exc.headers else ""
        exc.close()
        if code == 304:
            return FetchOutcome(status="not_modified")
        if code == 404:
            return FetchOutcome(status="not_found")
        if cf_mitigated:
            raise HarvestAbortError(
                f"Cloudflare challenge (HTTP {code}, {cf_mitigated}) for fish {fish_id}; aborting."
            ) from exc
        if code in (403, 429):
            raise HarvestAbortError(
                f"HTTP {code} received for fish {fish_id}; stopping immediately without retry."
            ) from exc
        raise HarvestAbortError(
            f"Unexpected HTTP {code} for fish {fish_id}; stopping immediately without retry."
        ) from exc
    except (URLError, OSError, EOFError, ValueError, zlib.error) as exc:
        raise HarvestAbortError(f"Network/read error for fish {fish_id}: {exc}") from exc


def harvest_icons(
    fish_ids: Sequence[int],
    cache_dir: Path,
    delay: float,
) -> tuple[int, int, list[int]]:
    """Sequentially fetch fish PNGs into ``cache_dir``.

    Returns ``(downloaded_count, not_modified_count, missing_404_ids)``.
    Aborts immediately with :class:`HarvestAbortError` on 429/403, Cloudflare
    challenges, invalid PNG payloads, or network errors.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    etags = _load_etags(cache_dir)
    downloaded = 0
    not_modified = 0
    missing_ids: list[int] = []

    for index, fish_id in enumerate(fish_ids):
        if index > 0 and delay > 0.0:
            time.sleep(delay)
        icon_path = cache_dir / f"{fish_id}.png"
        outcome = fetch_icon(fish_id, icon_path, etags.get(str(fish_id)))
        if outcome.status == "downloaded":
            if outcome.data is None:
                raise HarvestAbortError(f"Missing payload for downloaded fish {fish_id}.")
            _atomic_write_bytes(icon_path, outcome.data)
            if outcome.etag is not None:
                etags[str(fish_id)] = outcome.etag
                _save_etags(cache_dir, etags)
            downloaded += 1
        elif outcome.status == "not_modified":
            not_modified += 1
        elif outcome.status == "not_found":
            missing_ids.append(fish_id)

        done = index + 1
        if done % 50 == 0 or done == len(fish_ids):
            print(
                f"Progress: {done}/{len(fish_ids)} "
                f"(downloaded={downloaded}, 304={not_modified}, 404={len(missing_ids)})",
                flush=True,
            )

    return downloaded, not_modified, missing_ids


def build_descriptors_from_cache(
    fish_ids: Sequence[int],
    cache_dir: Path,
) -> tuple[list[FishIconDescriptor], list[int]]:
    """Compute ``FMD3`` descriptors for all cached PNGs matching ``fish_ids``."""
    records: list[FishIconDescriptor] = []
    missing_ids: list[int] = []
    for fish_id in sorted(fish_ids):
        icon_path = cache_dir / f"{fish_id}.png"
        if not icon_path.is_file():
            missing_ids.append(fish_id)
            continue
        records.append(compute_descriptor_from_png(fish_id, icon_path))
    return records, missing_ids


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Harvest FISHAO wiki fish PNGs and build offline FMD3 icon descriptors."
    )
    parser.add_argument(
        "--seed",
        type=Path,
        default=DEFAULT_SEED,
        help=f"Seed JSON containing catalog fish IDs (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Local gitignored directory for cached PNGs and etags.json (default: {DEFAULT_CACHE_DIR}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output FMD3 descriptor binary path (default: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY,
        help=f"Seconds to sleep between sequential network requests (default: {DEFAULT_DELAY}).",
    )
    parser.add_argument(
        "--rebuild-only",
        action="store_true",
        help="Rebuild descriptors purely from --cache-dir with zero network requests.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    args = _parse_args(argv)
    if args.delay < 0.0:
        print("Error: --delay must be non-negative.", file=sys.stderr)
        return 2
    fish_ids = load_seed_fish_ids(args.seed)
    print(f"Loaded {len(fish_ids)} fish IDs from {args.seed}.", flush=True)

    http_missing: list[int] = []
    if not args.rebuild_only:
        try:
            downloaded, not_modified, http_missing = harvest_icons(
                fish_ids,
                args.cache_dir,
                args.delay,
            )
            print(
                f"Harvest complete: downloaded={downloaded}, 304={not_modified}, "
                f"404={len(http_missing)}",
                flush=True,
            )
        except HarvestAbortError as exc:
            print(f"ABORTED (output untouched): {exc}", file=sys.stderr, flush=True)
            return 1

    try:
        records, cache_missing = build_descriptors_from_cache(fish_ids, args.cache_dir)
        if not records:
            raise ValueError(f"No fish PNGs found in {args.cache_dir}; refusing to write empty output.")
        payload = pack_fmd3(records)
        _atomic_write_bytes(args.output, payload)
    except (OSError, ValueError) as exc:
        print(f"ERROR building descriptors (output untouched): {exc}", file=sys.stderr, flush=True)
        return 1

    all_missing = sorted(set(http_missing) | set(cache_missing))
    print(
        f"Wrote {args.output}: {len(records)}/{len(fish_ids)} fish, "
        f"{len(payload)} bytes ({len(payload) / 1024.0:.1f} KiB).",
        flush=True,
    )
    if all_missing:
        print(f"Missing fish IDs ({len(all_missing)}): {all_missing}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
