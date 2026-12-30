"""Draw navi.ico, the figure on its disc. Uses only the standard library."""
import math
import struct
import sys
import zlib


def cover(distance, width):
    return max(0.0, min(1.0, width - distance + 0.5))


def segments():
    """The figure as short line segments in a 0..1 square."""
    points = []

    def bezier(a, b, c, d):
        for i in range(25):
            t = i / 24
            points.append(tuple((1 - t)**3 * a[k] + 3 * (1 - t)**2 * t * b[k] + 3 * (1 - t) * t * t * c[k] + t**3 * d[k] for k in (0, 1)))

    bezier((.30, .84), (.44, .84), (.44, .74), (.41, .66))
    bezier((.41, .66), (.37, .58), (.27, .53), (.27, .37))
    for i in range(49):
        angle = math.pi + math.pi * i / 48
        points.append((.5 + .23 * math.cos(angle), .37 + .23 * math.sin(angle)))
    bezier((.73, .37), (.73, .53), (.63, .58), (.59, .66))
    bezier((.59, .66), (.56, .74), (.56, .84), (.70, .84))
    return list(zip(points, points[1:]))


def draw(size):
    lines, rows = segments(), bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            u, v = (x + .5) / size, (y + .5) / size
            near = 9.0
            for (ax, ay), (bx, by) in lines:
                dx, dy = bx - ax, by - ay
                span = dx * dx + dy * dy
                t = max(0, min(1, ((u - ax) * dx + (v - ay) * dy) / span)) if span else 0
                near = min(near, math.hypot(u - ax - t * dx, v - ay - t * dy))
            centre = math.hypot(u - .5, v - .37)
            # Rounded blue tile with light coming from the head.
            qx, qy = max(abs(u - .5) - .30, 0), max(abs(v - .5) - .30, 0)
            tile = cover(math.hypot(qx, qy) * size, .19 * size)
            glow = math.exp(-near * 14) * .7 + math.exp(-centre * 5) * .5
            base = [2 + 20 * glow, 14 + 110 * glow, 70 + 185 * glow]
            disc = math.hypot((u - .5) / .40, (v - .86) / .10)
            if disc < 1:
                base = [c + (d - c) * .45 for c, d in zip(base, (60, 116, 255))]
            ink = max(cover(near * size, .052 * size), cover(centre * size, .095 * size))
            tint = (214, 241, 255) if centre < .12 else (143, 208, 255)
            rows += bytes(int(max(0, min(255, c + (t - c) * ink))) for c, t in zip(base, tint)) + bytes([int(255 * tile)])
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    sizes = (16, 24, 32, 48, 256)
    images = [draw(s) for s in sizes]
    offset, table = 6 + 16 * len(sizes), b""
    for size, image in zip(sizes, images):
        table += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    with open(sys.argv[1], "wb") as out:
        out.write(struct.pack("<HHH", 0, 1, len(sizes)) + table + b"".join(images))
