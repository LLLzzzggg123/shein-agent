"""在模型给出的候选区域提取像素边界，供图形位置和高度规则引用。

区域内需要可区分的主体和背景。裁切、低对比或缺少图像库时保留未知，
像素边框使用左上闭、右下开的坐标约定。
"""

from base64 import b64decode
from collections import Counter
from dataclasses import replace
from io import BytesIO


def measure_fact_regions(facts, requested, images, *, text_regions=()):
    try:
        from PIL import Image, ImageChops
    except ImportError:
        Image = ImageChops = None

    decoded = {}
    results = {}
    for name, boxes in requested.items():
        fact = facts[name]
        measured = []
        for row in fact.raw_value:
            page = row["page"]
            if Image is not None and page not in decoded:
                payload = images[page - 1].split(",", 1)[1]
                with Image.open(BytesIO(b64decode(payload))) as source:
                    decoded[page] = source.convert("RGB")
            image = decoded.get(page)
            if name in text_regions:
                measured.append(row | {box: _text_box(image, row[box]) for box in boxes})
            else:
                measured.append(row | {box: _pixel_box(image, row[box], Image, ImageChops) for box in boxes})
        results[name] = replace(fact, raw_value=tuple(measured))
    return results


def _image_box(image, approximate):
    width, height = image.size
    return tuple(round(value * size / 1000) for value, size in zip(approximate, (width, height, width, height)))


def _pixel_box(image, approximate, image_module, chops):
    if image is None or approximate is None:
        return None
    guess = _image_box(image, approximate)
    left, top, right, bottom = guess
    if left >= right or top >= bottom:
        return None
    for padding in (0.30, 0.55, 0.90):
        measured = _bounded_foreground(image, guess, padding, image_module, chops)
        if measured is not None:
            return measured
    return None


def _bounded_foreground(image, guess, padding, image_module, chops):
    width, height = image.size
    left, top, right, bottom = guess
    pad_x = max(round((right - left) * padding), round(width * 0.015), 2)
    pad_y = max(round((bottom - top) * padding), round(height * 0.015), 2)
    x1, y1, x2, y2 = (max(0, left - pad_x), max(0, top - pad_y),
                       min(width, right + pad_x), min(height, bottom + pad_y))
    region = image.crop((x1, y1, x2, y2))
    rw, rh = region.size
    borders = [(0, 0, rw, 1), (0, rh - 1, rw, rh), (0, 0, 1, rh), (rw - 1, 0, rw, rh)]
    colors = Counter(color for border in borders for color in region.crop(border).getdata())
    background, frequency = colors.most_common(1)[0]
    if frequency * 2 < colors.total():
        return None

    difference = chops.difference(region, image_module.new("RGB", region.size, background))
    red, green, blue = difference.split()
    contrast = chops.lighter(red, chops.lighter(green, blue))
    peak = contrast.getextrema()[1]
    if peak < 24:
        return None
    threshold = max(12, peak // 6)
    area = contrast.point([255 if value >= threshold else 0 for value in range(256)]).getbbox()
    if area is None or area[0] == 0 or area[1] == 0 or area[2] == rw or area[3] == rh:
        return None
    measured = [area[0] + x1, area[1] + y1, area[2] + x1, area[3] + y1]
    if max(left, measured[0]) >= min(right, measured[2]) or max(top, measured[1]) >= min(bottom, measured[3]):
        return None
    return measured


def _brightness(color):
    return (color[0] * 3 + color[1] * 6 + color[2]) // 10


def _text_box(image, approximate):
    """按候选行估计深色主墨迹。异色细线与整行底色不纳入文字跨度。"""
    if image is None or approximate is None:
        return None
    width, height = image.size
    left, top, right, bottom = _image_box(image, approximate)
    # 候选框经常只覆盖字段值。按同行扩展以纳入完整字段文字。
    pad_x = max(3, round(width * 0.17))
    pad_y = max(3, round(height * 0.07))
    x1, y1, x2, y2 = (max(0, left - pad_x), max(0, top - pad_y),
                       min(width, right + pad_x), min(height, bottom + pad_y))
    if x2 <= x1 or y2 <= y1:
        return None
    row_inks, color_counts = [], Counter()
    for y in range(y1, y2):
        colors = list(image.crop((x1, y, x2, y + 1)).getdata())
        background, count = Counter(colors).most_common(1)[0]
        if count * 2 < len(colors):
            row_inks.append([])
            continue
        maximum = _brightness(background) - 60
        inks = [(x, color) for x, color in enumerate(colors, x1) if _brightness(color) <= maximum]
        if len(inks) * 2 >= len(colors):
            inks = []
        color_counts.update(color for _, color in inks)
        row_inks.append(inks)
    if not color_counts:
        return None
    ink = color_counts.most_common(1)[0][0]
    lines = []
    for y, pixels in enumerate(row_inks, y1):
        xs = [x for x, color in pixels if max(abs(a - b) for a, b in zip(color, ink)) <= 35]
        if len(xs) < 3:
            continue
        if lines and y - lines[-1][3] <= 2:
            previous = lines[-1]
            previous[:] = [min(previous[0], xs[0]), previous[1], max(previous[2], xs[-1] + 1), y + 1]
        else:
            lines.append([xs[0], y, xs[-1] + 1, y + 1])
    candidates = [box for box in lines if box[3] - box[1] >= 4 and box[0] > x1 and box[2] < x2
                  and max(left, box[0]) < min(right, box[2])]
    if not candidates:
        return None
    exact = min(candidates, key=lambda box: abs(box[1] + box[3] - top - bottom))
    if exact[1] == y1 or exact[3] == y2:
        return None
    return [value * 1000 / size for value, size in zip(exact, (width, height, width, height))]
