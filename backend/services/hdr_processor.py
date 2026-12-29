"""HDR image processing: JXR decode, HDR PNG handling, tone-mapping to SDR.

HDR captures arrive as either:
  - JPEG XR (.jxr) from Special K or the Xbox Game Bar: linear scRGB in half
    floats, where 1.0 is 80 nits
  - PNG (.png) from Special K: 16-bit PQ (HDR10) values with BT.2020 colours

A 16-bit PNG can also be an ordinary SDR picture, so its colour chunks decide how
it is read, never its bit depth. Every decoder here returns linear scRGB.

The gallery shows SDR JPEGs made by tone-mapping. The original file is preserved
on disk so the user can download the true HDR asset.
"""

from __future__ import annotations

import logging
import zlib
from pathlib import Path
from typing import Literal, NamedTuple

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)


# JXR file magic — the "GUID" at offset 0 for a Windows Media Photo /
# JPEG XR container. The first 3 bytes are always 0x49 0x49 0xBC.
# https://en.wikipedia.org/wiki/JPEG_XR#File_format
JXR_MAGIC = b"\x49\x49\xbc"

# Lazily import imagecodecs — heavy dep, only needed for JXR.
_imagecodecs = None


def _get_imagecodecs():
    global _imagecodecs
    if _imagecodecs is None:
        import imagecodecs  # noqa: WPS433

        _imagecodecs = imagecodecs
    return _imagecodecs


# ── Detection ────────────────────────────────────────────────────────────────


def is_jxr(file_path: Path) -> bool:
    """Return True if the file is a JPEG XR by magic bytes."""
    try:
        with open(file_path, "rb") as f:
            head = f.read(3)
        return head == JXR_MAGIC
    except OSError:
        return False


def is_hdr_png(file_path: Path) -> bool:
    """Recognize 16-bit PNGs from IHDR, before Pillow reduces RGB to 8 bits.

    They need this module's decoder, but only ``is_hdr_source`` says whether the
    picture is HDR.
    """
    try:
        with file_path.open("rb") as stream:
            header = stream.read(29)
        return (len(header) == 29 and header[:8] == b"\x89PNG\r\n\x1a\n"
                and header[12:16] == b"IHDR" and header[24] == 16)
    except OSError:
        return False


def is_hdr_source(file_path: Path) -> bool:
    """Return True if a file holds an HDR picture: a JXR, or a PNG with PQ or HLG values."""
    if is_jxr(file_path):
        return True
    encoding = read_png_encoding(file_path)
    return encoding is not None and encoding.is_hdr


def needs_hdr_decoder(file_path: Path) -> bool:
    """Return True for files Pillow can't read faithfully: HDR sources and 16-bit PNGs."""
    return is_hdr_png(file_path) or is_hdr_source(file_path)


# ── PNG colour encoding ──────────────────────────────────────────────────────


class PngEncoding(NamedTuple):
    """How a PNG's numbers relate to light."""

    transfer: str  # "pq", "hlg", "linear", "srgb" or "gamma"
    primaries: str = "bt709"  # "bt709", "bt2020" or "p3"
    gamma: float = 2.2  # decoding exponent, for transfer "gamma"

    @property
    def is_hdr(self) -> bool:
        return self.transfer in ("pq", "hlg")


# Code points from ITU-T H.273, used by cICP and by the ICC ``cicp`` tag.
_CICP_PRIMARIES = {1: "bt709", 9: "bt2020", 12: "p3"}
_CICP_TRANSFERS = {8: "linear", 16: "pq", 18: "hlg"}
# Short names libjxl gives the profiles it writes, e.g. RGB_D65_202_Rel_PeQ.
_ICC_NAME_TRANSFERS = {b"PeQ": "pq", b"HLG": "hlg", b"Lin": "linear"}
_ICC_NAME_PRIMARIES = {b"202": "bt2020", b"DCI": "p3"}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_PNG_CHUNKS = 1000
_MAX_COLOUR_CHUNK_BYTES = 4 * 1024 * 1024
_COLOUR_CHUNKS = {b"cICP", b"iCCP", b"sRGB", b"gAMA", b"cHRM", b"cLLI", b"cLLi", b"mDCV", b"mDCv"}


def _read_colour_chunks(file_path: Path) -> dict[bytes, bytes] | None:
    """Return a PNG's colour chunks, which all come before its pixels. None: not a PNG."""
    chunks: dict[bytes, bytes] = {}
    try:
        with open(file_path, "rb") as stream:
            if stream.read(8) != _PNG_SIGNATURE:
                return None
            for _ in range(_MAX_PNG_CHUNKS):
                head = stream.read(8)
                if len(head) < 8 or head[4:] in (b"IDAT", b"IEND"):
                    break
                length = int.from_bytes(head[:4], "big")
                if head[4:] in _COLOUR_CHUNKS and length <= _MAX_COLOUR_CHUNK_BYTES:
                    chunks[head[4:]] = stream.read(length)
                    stream.seek(4, 1)
                else:
                    stream.seek(length + 4, 1)
    except OSError:
        return None
    return chunks


def _from_cicp(primaries: int, transfer: int) -> PngEncoding:
    # Every other transfer in use for pictures is an SDR curve close to sRGB.
    return PngEncoding(
        _CICP_TRANSFERS.get(transfer, "srgb"), _CICP_PRIMARIES.get(primaries, "bt709")
    )


def _from_icc(chunk: bytes) -> PngEncoding | None:
    """Read the encoding a colour profile states by code point or by name."""
    name, _, packed = chunk.partition(b"\0")
    try:
        # packed[0] is the compression method, always 0 (zlib).
        profile = zlib.decompressobj().decompress(packed[1:], _MAX_COLOUR_CHUNK_BYTES)
    except zlib.error:
        profile = b""
    count = min(int.from_bytes(profile[128:132], "big"), 100)
    for index in range(count):
        entry = profile[132 + index * 12:144 + index * 12]
        if entry[:4] == b"cicp":
            offset = int.from_bytes(entry[4:8], "big")
            tag = profile[offset:offset + 12]
            if len(tag) == 12:
                return _from_cicp(tag[8], tag[9])
    parts = name.split(b"_")
    transfer = _ICC_NAME_TRANSFERS.get(parts[-1])
    if len(parts) >= 4 and transfer:
        primaries = next((_ICC_NAME_PRIMARIES[p] for p in parts if p in _ICC_NAME_PRIMARIES), "bt709")
        return PngEncoding(transfer, primaries)
    return None


def _is_bt2020(chrm: bytes) -> bool:
    if len(chrm) != 32:
        return False
    red_x, red_y, green_x, green_y = (
        int.from_bytes(chrm[i:i + 4], "big") / 100_000 for i in range(8, 24, 4)
    )
    return (abs(red_x - 0.708) < 0.01 and abs(red_y - 0.292) < 0.01
            and abs(green_x - 0.170) < 0.01 and abs(green_y - 0.797) < 0.01)


def read_png_encoding(file_path: Path) -> PngEncoding | None:
    """Work out a PNG's colour encoding from its chunks. None: not a PNG.

    In the order the PNG specification gives them: cICP, the ICC profile, sRGB, then
    gAMA. A file with none of them is sRGB, as every viewer treats it.
    """
    chunks = _read_colour_chunks(file_path)
    if chunks is None:
        return None
    cicp = chunks.get(b"cICP", b"")
    if len(cicp) == 4:
        return _from_cicp(cicp[0], cicp[1])
    if b"iCCP" in chunks:
        encoding = _from_icc(chunks[b"iCCP"])
        if encoding:
            return encoding
    # HDR10 brightness metadata next to BT.2020 colours only makes sense for PQ.
    if _is_bt2020(chunks.get(b"cHRM", b"")) and chunks.keys() & {b"cLLI", b"cLLi", b"mDCV", b"mDCv"}:
        return PngEncoding("pq", "bt2020")
    if b"sRGB" in chunks or b"iCCP" in chunks:
        return PngEncoding("srgb")
    gama = int.from_bytes(chunks.get(b"gAMA", b""), "big") / 100_000
    if not 0.1 <= gama <= 10 or abs(gama - 0.45455) < 0.001:
        return PngEncoding("srgb")
    if abs(gama - 1.0) < 0.001:
        return PngEncoding("linear")
    return PngEncoding("gamma", gamma=1 / gama)


# ── Decoding ─────────────────────────────────────────────────────────────────

# imagecodecs decodes without Pillow's MAX_IMAGE_PIXELS check, so the same cap
# (image_processor sets it to 144 MP) is applied here from the file header.
def _check_pixel_cap(width: int, height: int, file_path: Path) -> None:
    limit = Image.MAX_IMAGE_PIXELS
    if limit and width * height > limit:
        raise ValueError(f"{file_path.name} is {width}x{height}, over the {limit:,} pixel limit")


def decode_jxr(file_path: Path) -> np.ndarray:
    """Decode a JPEG XR file to an HxWx3 float32 array of linear scRGB.

    1.0 is 80 nits; highlights go far above it and colours outside sRGB have
    negative channels.
    """
    codecs = _get_imagecodecs()
    dims = read_jxr_header_dimensions(file_path)
    if dims:
        _check_pixel_cap(*dims, file_path)
    data = file_path.read_bytes()
    arr = codecs.jpegxr_decode(data)

    # imagecodecs returns the decoded array in its native dtype:
    # uint8 / uint16 / float16 / float32 depending on the source. JPEG XR's
    # integer formats hold sRGB values, its float formats linear scRGB.
    if arr.dtype in (np.uint8, np.uint16):
        out = _srgb_eotf(arr.astype(np.float32) / np.iinfo(arr.dtype).max)
    elif arr.dtype == np.float16:
        out = arr.astype(np.float32)
    elif arr.dtype == np.float32:
        out = arr
    else:
        out = arr.astype(np.float32)

    # Drop alpha channel if present
    if out.ndim == 3 and out.shape[2] == 4:
        out = out[:, :, :3]
    elif out.ndim == 2:
        # Grayscale → broadcast to RGB
        out = np.stack([out, out, out], axis=-1)

    return out


def decode_hdr_png(file_path: Path) -> np.ndarray:
    """Read all channels at native precision, 0..1 as stored; Pillow truncates RGB16 to RGB8."""
    with Image.open(file_path) as header:  # lazy: reads only the IHDR
        _check_pixel_cap(*header.size, file_path)
    arr = _get_imagecodecs().png_decode(file_path.read_bytes())
    maximum = np.iinfo(arr.dtype).max if np.issubdtype(arr.dtype, np.integer) else 1.0
    out = arr.astype(np.float32) / maximum
    if out.ndim == 2:
        out = np.repeat(out[:, :, None], 3, axis=2)
    elif out.shape[2] < 3:
        out = np.repeat(out[:, :, :1], 3, axis=2)
    return out[:, :, :3]


SCRGB_WHITE_NITS = 80.0

# Linear RGB in the source's primaries to linear RGB in sRGB's, all with a D65 white.
_TO_BT709 = {
    "bt2020": np.array([[1.660491, -0.587641, -0.072850],
                        [-0.124550, 1.132900, -0.008349],
                        [-0.018151, -0.100579, 1.118730]], dtype=np.float32),
    "p3": np.array([[1.224940, -0.224940, 0.0],
                    [-0.042057, 1.042057, 0.0],
                    [-0.019638, -0.078636, 1.098274]], dtype=np.float32),
}


def _srgb_eotf(values: np.ndarray) -> np.ndarray:
    return np.where(
        values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4
    ).astype(np.float32)


def _pq_eotf(values: np.ndarray) -> np.ndarray:
    """SMPTE ST 2084: a 0..1 signal to nits."""
    root = np.power(values, 1 / 78.84375)
    return 10_000 * np.power(
        np.fmax(root - 0.8359375, 0) / (18.8515625 - 18.6875 * root), 1 / 0.1593017578125
    )


def _hlg_inverse_oetf(values: np.ndarray) -> np.ndarray:
    """ITU-R BT.2100 HLG: a 0..1 signal to scene light."""
    return np.where(
        values <= 0.5, values ** 2 / 3, (np.exp((values - 0.55991073) / 0.17883277) + 0.28466892) / 12
    )


_LUMA_BT2020 = np.array([0.2627, 0.6780, 0.0593], dtype=np.float32)
_CURVE_STEPS = 65535


def _apply_curve(samples: np.ndarray, curve) -> np.ndarray:
    """Apply a 0..1 transfer curve through a table with an entry per 16-bit value."""
    table = curve(np.linspace(0.0, 1.0, _CURVE_STEPS + 1)).astype(np.float32)
    return table[(samples * _CURVE_STEPS + 0.5).astype(np.uint16)]


def _png_to_scrgb(samples: np.ndarray, encoding: PngEncoding) -> np.ndarray:
    """Turn PNG samples into linear RGB with sRGB colours.

    HDR files come out as scRGB (1.0 is 80 nits). An SDR file has no absolute
    brightness: its 1.0 is white.
    """
    if encoding.transfer == "pq":
        rgb = _apply_curve(samples, lambda v: _pq_eotf(v) / SCRGB_WHITE_NITS)
    elif encoding.transfer == "hlg":
        # The reference display: 1,000 nits, system gamma 1.2.
        scene = _apply_curve(samples, _hlg_inverse_oetf)
        luma = np.fmax(scene @ _LUMA_BT2020, 1e-6)
        rgb = scene * (1000 / SCRGB_WHITE_NITS * luma ** 0.2)[..., None]
    elif encoding.transfer == "linear":
        rgb = samples
    elif encoding.transfer == "gamma":
        rgb = _apply_curve(samples, lambda v: v ** encoding.gamma)
    else:
        rgb = _apply_curve(samples, _srgb_eotf)
    matrix = _TO_BT709.get(encoding.primaries)
    return rgb if matrix is None else rgb @ matrix.T


# ── Tone-mapping ─────────────────────────────────────────────────────────────

ToneMapAlgorithm = Literal["natural", "reinhard", "aces", "clip"]
DEFAULT_TONE_MAP: ToneMapAlgorithm = "natural"


def _exposed(rgb: np.ndarray, scale: float) -> np.ndarray:
    """Scale into a new array with negatives and NaN set to 0.

    scRGB captures store wide-gamut colours as negative channel values. Reinhard
    and ACES turn large negatives into bright output (Reinhard's x/(1+x)
    is > 1 for x < -1, ACES tends to ~1), which showed up as white specks in
    saturated highlights. fmax also maps NaN to 0. Done in place: no extra copy.
    """
    x = rgb * scale
    np.fmax(x, 0.0, out=x)
    return x


# "Natural" shows a capture the way an HDR screen does: shadows and midtones keep
# their contrast, and only the brightest part is compressed. SDR white follows the
# picture between these limits, because games differ widely in how bright they
# render paper white, and a dark scene should stay readable next to other captures.
_REFERENCE_WHITE_NITS = 203.0  # ITU-R BT.2408
_MIN_WHITE_NITS = 100.0
_MAX_WHITE_NITS = 320.0
_WHITE_ADAPTATION = 0.6  # 0: always the reference white, 1: follow the picture fully
_SHOULDER_START = 0.6  # below this share of white nothing is compressed
_MAX_PEAK = 12.0  # brightest value, in whites, that still gets its own shade
_HUE_PRESERVATION = 0.65  # the rest lets fire and lamps drift toward white, as film does
_STATISTICS_PIXELS = 500_000


def _shoulder(x: np.ndarray, peak: float) -> np.ndarray:
    """Straight up to _SHOULDER_START, then a smooth bend that reaches 1.0 at ``peak``."""
    span = 1.0 - _SHOULDER_START
    limit = (peak - _SHOULDER_START) / span
    over = np.fmax(x - _SHOULDER_START, 0.0) / span
    bent = np.fmin(over * (1.0 + over / limit ** 2) / (1.0 + over), 1.0)
    return np.fmin(x, _SHOULDER_START) + span * bent


def _natural(rgb: np.ndarray, exposure: float = 1.0) -> np.ndarray:
    """Tone-map scRGB with a white level and a shoulder that fit the picture."""
    height, width = rgb.shape[:2]
    step = max(1, int((height * width / _STATISTICS_PIXELS) ** 0.5))
    brightest = np.fmax(rgb[::step, ::step], 0.0).max(axis=-1) * SCRGB_WHITE_NITS
    bright, peak_nits = (float(v) for v in np.percentile(brightest, (99, 99.9)))

    adapted = (max(bright, 1.0) / _REFERENCE_WHITE_NITS) ** _WHITE_ADAPTATION
    white = min(max(_REFERENCE_WHITE_NITS * adapted, _MIN_WHITE_NITS), _MAX_WHITE_NITS)
    scale = SCRGB_WHITE_NITS / white * exposure
    peak = min(peak_nits / SCRGB_WHITE_NITS * scale, _MAX_PEAK)

    x = _exposed(rgb, scale)
    if peak <= 1.0:
        return np.minimum(x, 1.0, out=x)
    # Scaling all three channels alike keeps the hue; bending each one on its own
    # lets very bright colours lose saturation. Blend the two.
    strongest = np.maximum(np.maximum(x[..., 0], x[..., 1]), x[..., 2])
    ratio = _shoulder(strongest, peak) / np.fmax(strongest, 1e-6) * _HUE_PRESERVATION
    out = _shoulder(x, peak) * (1.0 - _HUE_PRESERVATION)
    x *= ratio[..., None]
    out += x
    return np.minimum(out, 1.0, out=out)


def _reinhard(rgb: np.ndarray, exposure: float = 1.0) -> np.ndarray:
    """Reinhard tone-mapping — soft rolloff into highlights.

    out = (x * exp) / (1 + x * exp)
    """
    x = _exposed(rgb, exposure)
    return x / (1.0 + x)


def _aces(rgb: np.ndarray, exposure: float = 1.0) -> np.ndarray:
    """ACES filmic tone curve (Narkowicz approximation)."""
    x = _exposed(rgb, exposure * 0.6)  # ACES expects pre-exposure scale
    a = 2.51
    b = 0.03
    c = 2.43
    d = 0.59
    e = 0.14
    return np.clip((x * (a * x + b)) / (x * (c * x + d) + e), 0.0, 1.0)


def _clip(rgb: np.ndarray, exposure: float = 1.0) -> np.ndarray:
    """Hard clip at 1.0 after exposure adjustment — fastest, blows highlights."""
    x = _exposed(rgb, exposure)
    return np.minimum(x, 1.0, out=x)


_TONE_MAPPERS = {
    "natural": _natural,
    "reinhard": _reinhard,
    "aces": _aces,
    "clip": _clip,
}
TONE_MAP_ALGORITHMS = frozenset(_TONE_MAPPERS)


def tone_map(
    rgb: np.ndarray,
    algorithm: ToneMapAlgorithm = DEFAULT_TONE_MAP,
    exposure: float = 1.0,
) -> np.ndarray:
    """Apply tone-mapping to linear scRGB. Returns float32 in [0, 1]."""
    mapper = _TONE_MAPPERS.get(algorithm, _TONE_MAPPERS[DEFAULT_TONE_MAP])
    return mapper(rgb, exposure).astype(np.float32)


def _srgb_oetf(rgb: np.ndarray) -> np.ndarray:
    a = 0.055
    threshold = 0.0031308
    return np.where(
        rgb <= threshold,
        rgb * 12.92,
        (1.0 + a) * np.power(rgb, 1.0 / 2.4) - a,
    )


# The OETF over a 4K frame costs a pow() per channel per pixel (~1 s). Linear
# values quantized to 16 bits are far finer than the 8-bit output, so a
# 64 Ki-entry table gives the same codes for a fraction of the work.
_SRGB_LUT_MAX = 65535
_SRGB_LUT = (
    _srgb_oetf(np.linspace(0.0, 1.0, _SRGB_LUT_MAX + 1)) * 255.0 + 0.5
).astype(np.uint8)


def to_8bit_srgb(rgb_linear: np.ndarray) -> np.ndarray:
    """Apply sRGB OETF and convert to uint8.

    The tone-mapped output is approximately scene-linear in [0, 1]; encode it
    with the sRGB transfer function so it looks correct on standard displays.
    """
    index = np.clip(rgb_linear, 0.0, 1.0).astype(np.float32, copy=False)
    index *= _SRGB_LUT_MAX
    index += 0.5
    return _SRGB_LUT[index.astype(np.uint16)]


# ── Public API ───────────────────────────────────────────────────────────────


def render_sdr_pil(
    file_path: Path,
    algorithm: ToneMapAlgorithm = DEFAULT_TONE_MAP,
    exposure: float = 1.0,
) -> Image.Image | None:
    """Decode a JXR or PNG and return what an SDR screen should show, as Pillow RGB.

    Only HDR pictures are tone-mapped. A 16-bit SDR PNG keeps its colours. Returns
    None if the file is neither format. Raises on decode/tone-map failure.
    """
    if is_jxr(file_path):
        rgb, is_hdr = decode_jxr(file_path), True
    else:
        encoding = read_png_encoding(file_path)
        if encoding is None:
            return None
        rgb, is_hdr = _png_to_scrgb(decode_hdr_png(file_path), encoding), encoding.is_hdr
    if is_hdr:
        rgb = tone_map(rgb, algorithm=algorithm, exposure=exposure)
    return Image.fromarray(to_8bit_srgb(rgb))


_JXR_TAG_WIDTH = 0xBC80
_JXR_TAG_HEIGHT = 0xBC81


def read_jxr_header_dimensions(file_path: Path) -> tuple[int, int] | None:
    """Read width/height from the JPEG XR container's first IFD without decoding."""
    try:
        with open(file_path, "rb") as stream:
            header = stream.read(8)
            if len(header) < 8 or header[:3] != JXR_MAGIC:
                return None
            stream.seek(int.from_bytes(header[4:8], "little"))
            count_bytes = stream.read(2)
            if len(count_bytes) < 2:
                return None
            count = int.from_bytes(count_bytes, "little")
            if count > 256:
                return None
            entries = stream.read(count * 12)
    except OSError:
        return None
    values: dict[int, int] = {}
    for offset in range(0, len(entries) - 11, 12):
        tag = int.from_bytes(entries[offset:offset + 2], "little")
        if tag not in (_JXR_TAG_WIDTH, _JXR_TAG_HEIGHT):
            continue
        field_type = int.from_bytes(entries[offset + 2:offset + 4], "little")
        raw = entries[offset + 8:offset + 12]
        if field_type == 3:  # SHORT
            values[tag] = int.from_bytes(raw[:2], "little")
        elif field_type == 4:  # LONG
            values[tag] = int.from_bytes(raw, "little")
    width, height = values.get(_JXR_TAG_WIDTH), values.get(_JXR_TAG_HEIGHT)
    if width and height:
        return width, height
    return None


def get_hdr_dimensions(file_path: Path) -> tuple[int, int] | None:
    """Get (width, height) for an HDR source without a full decode if possible."""
    if is_jxr(file_path):
        dims = read_jxr_header_dimensions(file_path)
        if dims:
            return dims
        # Unusual container layout: fall back to a full decode.
        try:
            arr = decode_jxr(file_path)
            return (arr.shape[1], arr.shape[0])
        except Exception:
            return None
    if is_hdr_png(file_path):
        try:
            with Image.open(file_path) as img:
                return img.size
        except Exception:
            return None
    return None
