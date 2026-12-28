"""Bounded base-10 scale for normalized socket profiles on firmware."""

from decimal import Decimal
import re
import struct

from .panel_model import socket_float


_DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?")
_MIN_NORMAL = 2.0 ** -126
_WIRE_BYTES = 64


def decode_socket_scale(value: str) -> float:
    if not isinstance(value, str) or len(value) > _WIRE_BYTES or not _DECIMAL.fullmatch(value):
        raise ValueError("Socket wire scale requires a decimal string without signs, exponents or redundant zeros")
    scale = socket_float(float(value), "Socket wire scale")
    single = struct.unpack("f", struct.pack("f", scale))[0]
    if single < _MIN_NORMAL:
        raise ValueError("Socket wire scale must be a positive normal 32-bit float")
    return scale


def encode_socket_scale(value: int | float) -> str:
    scale = socket_float(value, "Socket wire scale")
    text = format(Decimal(str(scale)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    decode_socket_scale(text)
    return text
