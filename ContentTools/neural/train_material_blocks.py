"""Fit a compact dense decoder to 4×4 blocks of one RGB base-color texture."""

import argparse
import hashlib
import json
import struct
import time
from pathlib import Path

import numpy as np
from PIL import Image


BLOCK = 4
LATENTS = 8
CHANNELS = 3
BLOB_MAGIC = 0x544D4E50  # PNMT, little endian


def pack_decoder(basis, mean):
    dimensions, latents = basis.shape
    header = struct.pack("<8I", 0x31574E50, 3, 1, 0, latents, dimensions, 0, 0)
    layer = struct.pack("<IIIBBBBII", 0, latents, dimensions, 0, 0, 0, 0, 0, 0)
    return header + layer + basis.astype("<f4").tobytes() + mean.astype("<f4").tobytes()


def train(source, output):
    started = time.perf_counter()
    with Image.open(source) as image:
        if image.mode != "RGB" or not (1 <= image.width <= 8192 and 1 <= image.height <= 8192):
            raise ValueError("expected an RGB texture with dimensions in 1–8192 pixels")
        pixels = np.asarray(image, dtype=np.float64)
    height, width, _ = pixels.shape
    pad_y = (-height) % BLOCK
    pad_x = (-width) % BLOCK
    padded = np.pad(pixels, ((0, pad_y), (0, pad_x), (0, 0)), mode="edge")
    rows, cols = padded.shape[0] // BLOCK, padded.shape[1] // BLOCK
    blocks = padded.reshape(rows, BLOCK, cols, BLOCK, CHANNELS).transpose(0, 2, 1, 3, 4)
    flat = blocks.reshape(rows * cols, -1)

    # For squared reconstruction error, the leading covariance eigenvectors
    # are the best linear rank-limited basis. Quantization scales are folded
    # into the decoder weights so the payload needs no per-block scales.
    mean = flat.mean(axis=0)
    centered = flat - mean
    covariance = np.einsum("bi,bj->ij", centered, centered)
    _, vectors = np.linalg.eigh(covariance)
    basis = vectors[:, -LATENTS:][:, ::-1]
    pivot = np.argmax(np.abs(basis), axis=0)
    basis = basis * np.where(basis[pivot, np.arange(LATENTS)] < 0, -1, 1)
    training_codes = np.einsum("bi,ij->bj", centered, basis)
    scale = np.maximum(np.abs(training_codes).max(axis=0) / 127, 1e-9)
    codes = np.clip(np.rint(training_codes / scale), -127, 127).astype(np.int8)
    dense = pack_decoder(basis * scale, mean)
    blob = struct.pack("<7I", BLOB_MAGIC, 1, width, height, BLOCK, LATENTS, len(dense))
    blob += dense + codes.tobytes()
    output.write_bytes(blob)
    print(json.dumps({
        "model": "mean-centred block PCA with signed 8-bit latents",
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "payload_sha256": hashlib.sha256(blob).hexdigest(),
        "source_file_bytes": source.stat().st_size,
        "raw_rgb_bytes": width * height * CHANNELS,
        "compressed_bytes": len(blob),
        "blocks": rows * cols,
        "training_seconds": time.perf_counter() - started,
    }))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    train(args.source, args.output)


if __name__ == "__main__":
    main()
