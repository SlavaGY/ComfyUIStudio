"""Refine approximate VL coordinates using enclosed white speech bubbles.

Flooding is bounded. Open backgrounds and joined/irregular captions retain
the model's box with a small margin, for manual review rather than large erasure.
"""

from collections import deque

from PySide6.QtGui import QImage


def refine_white_boxes(image, blocks):
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    pixels = bytes(gray.constBits())
    width, height, stride = gray.width(), gray.height(), gray.bytesPerLine()
    limit = min(250000, width * height // 4)
    result = []
    for i, block in enumerate(blocks):
        x0, y0, x1, y1 = block["bbox"]
        center_x, center_y = int((x0 + x1) * width / 2000), int((y0 + y1) * height / 2000)
        seed = None
        for dy in range(-16, 17):
            for dx in range(-16, 17):
                x, y = center_x + dx, center_y + dy
                # Avoid isolated white holes inside letters (O, A, etc.).
                if (3 <= x < width - 3 and 3 <= y < height - 3
                        and all(pixels[y * stride + x + d] >= 240
                                and pixels[(y + d) * stride + x] >= 240 for d in range(-3, 4))):
                    seed = y * stride + x
                    break
            if seed is not None:
                break
        # A few pixels of padding also protect against antialiasing and small
        # coordinate rounding errors when no enclosed white region is found.
        margin_x, margin_y = 18000 / width, 18000 / height
        fallback = [max(0, x0 - margin_x), max(0, y0 - margin_y),
                    min(1000, x1 + margin_x), min(1000, y1 + margin_y)]
        box = fallback
        if seed is not None:
            queue, visited = deque([seed]), {seed}
            rows = {}
            touches_edge = False
            while queue and len(visited) <= limit:
                point = queue.popleft()
                y, x = divmod(point, stride)
                if x == 0 or x == width - 1 or y == 0 or y == height - 1:
                    touches_edge = True
                    break
                bounds = rows.setdefault(y, [x, x])
                bounds[0], bounds[1] = min(bounds[0], x), max(bounds[1], x)
                for neighbor in (point - 1, point + 1, point - stride, point + stride):
                    if neighbor not in visited and pixels[neighbor] >= 240:
                        visited.add(neighbor)
                        queue.append(neighbor)
            if not queue and not touches_edge and len(visited) <= limit and rows:
                left = min(row[0] for row in rows.values())
                right = max(row[1] for row in rows.values())
                top, bottom = min(rows), max(rows)
                area = (right - left + 1) * (bottom - top + 1)
                if len(visited) > 100:
                    # Padding in a joined caption must not cross its outline.
                    fy0 = max(top + 3, int(fallback[1] * height / 1000))
                    fy1 = min(bottom - 3, int(fallback[3] * height / 1000))
                    spans = [rows[y] for y in range(fy0, fy1 + 1) if y in rows]
                    if spans:
                        fx0 = max(int(fallback[0] * width / 1000), max(r[0] for r in spans) + 3)
                        fx1 = min(int(fallback[2] * width / 1000), min(r[1] for r in spans) - 3)
                        if fx1 > fx0 and fy1 > fy0:
                            box = [fx0 / width * 1000, fy0 / height * 1000,
                                   fx1 / width * 1000, fy1 / height * 1000]
                # Reject boxes joining two captions, or a large irregular region.
                others = any(left < (b["bbox"][0] + b["bbox"][2]) * width / 2000 < right
                             and top < (b["bbox"][1] + b["bbox"][3]) * height / 2000 < bottom
                             for j, b in enumerate(blocks) if i != j)
                if area and len(visited) / area > 0.78 and not others:
                    ink = []
                    for y in range(top + 3, bottom - 2):
                        start, end = rows.get(y, [0, 0])
                        for x in range(start + 3, end - 2):
                            if pixels[y * stride + x] < 170:
                                ink.append((x, y))
                    if len(ink) >= 12:
                        ink_left = min(p[0] for p in ink)
                        ink_right = max(p[0] for p in ink)
                        ink_top = min(p[1] for p in ink)
                        ink_bottom = max(p[1] for p in ink)
                        # Only accept local refinements; a guessed point inside
                        # a different panel must not expand into unrelated artwork.
                        if (ink_right - ink_left) * (ink_bottom - ink_top) < max(
                            3 * (x1 - x0) * width / 1000 * (y1 - y0) * height / 1000, 5000
                        ):
                            box = [(max(left + 2, ink_left - 5)) / width * 1000,
                                   (max(top + 2, ink_top - 5)) / height * 1000,
                                   (min(right - 2, ink_right + 6)) / width * 1000,
                                   (min(bottom - 2, ink_bottom + 6)) / height * 1000]
        # A bright sliver in lettering/artwork must not collapse the OCR box.
        # In particular, colored covers contain many narrow white highlights.
        if (box[2] - box[0] < (x1 - x0) * 0.5 or box[3] - box[1] < (y1 - y0) * 0.5):
            box = fallback
        result.append({**block, "bbox": [round(value, 2) for value in box]})
    return result
