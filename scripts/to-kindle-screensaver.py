# -*- coding: utf-8 -*-
"""把一张图转成 Kindle 熄屏封面（默认 8-bit 灰度 PNG；彩屏机型可加 --color 保留彩色）。

用法：
  python to-kindle-screensaver.py <输入图> <输出.png> [宽x高]
  例： ... <src> <out> 1072x1448

尺寸传第三个参数（从设备 kss-agent.sh detect 拿到），不传则默认 1072x1448。
只用 Pillow。独立文件而非 python -c 内联代码——避免被安全软件判为动态代码执行。

修复 2026-11-28：
  ① 尺寸校验宽高为正数（原来 0x0/负数直接抛 Pillow 底层异常，提示不友好）
  ② split("x", 1) 限制分段；Image.open 用 with 上下文释放句柄（批量转换不累积）
  ③ 第二轮：尺寸加上限 64-4096（防 999999x999999 撑爆内存），并对齐已知 Kindle 机型表；
     非白名单尺寸可用但会给提示（用户自定义尺寸仍放行）
"""
import sys

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

DEFAULT = (1072, 1448)
MIN_DIM, MAX_DIM = 64, 4096
# 已知 Kindle 屏保尺寸白名单（来自 kss-devices.ps1 / models.py，2026-11-28 核查）
KNOWN_SIZES = {(600, 800), (824, 1200), (768, 1024), (1072, 1448),
               (1236, 1648), (1264, 1680), (1860, 2480)}


def _bayer_quantize(im, levels=16):
    """把 RGB 降成 levels 级/通道（16 级=4096 色）并用 4×4 Bayer 有序抖动。

    做法：4×4 抖动矩阵，按 (y%4, x%4) 分 16 个相位；每个相位用 bytes.translate
    （C 实现）改写该相位的像素，全程没有逐像素 Python 循环，也不需要 numpy。
    """
    bayer = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
    W, H = im.size
    step = levels - 1
    raw = im.tobytes()
    buf = bytearray(raw)
    stride = W * 3
    for by in range(4):
        for bx in range(4):
            thr = (bayer[by][bx] + 0.5) / 16.0 - 0.5          # -0.47 .. +0.47
            # 关键：先把「加过抖动的值」取整到 16 级之一，再映射回 0-255；
            # 少了 round 这一步会得到非 16 级的值，等于没量化。
            table = bytes(
                max(0, min(255, int(round(
                    float(round(max(0.0, min(float(step), v / 255.0 * step + thr))))
                    / step * 255))))
                for v in range(256))
            for y in range(by, H, 4):
                base = y * stride
                for c in range(3):
                    start = base + c + bx * 3
                    end = base + stride
                    seg = buf[start:end:12]                    # 每 4 个像素取 1 个（4px*3B）
                    if seg:
                        buf[start:end:12] = seg.translate(table)
    return Image.frombytes("RGB", (W, H), bytes(buf))


def convert(src, out, size=DEFAULT, color=False, contain=False, boost=False):
    W, H = size
    if not (MIN_DIM <= W <= MAX_DIM and MIN_DIM <= H <= MAX_DIM):
        raise ValueError("尺寸宽高须在 %d-%d 之间：%sx%s" % (MIN_DIM, MAX_DIM, W, H))
    if (W, H) not in KNOWN_SIZES:
        print("提示：%sx%s 不在已知 Kindle 机型尺寸表，请确认设备确实用此尺寸。" % (W, H),
              file=sys.stderr)
    with Image.open(src) as img:
        im = ImageOps.exif_transpose(img).convert("RGB")
    fg = im.copy()
    fg.thumbnail((W, H), Image.LANCZOS)
    if contain:
        # --contain：整图完整放入屏幕，四周补白（KOReader 式），不裁内容、不模糊放大。
        bg = Image.new("RGB", (W, H), (255, 255, 255))
        bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    else:
        # 默认：同图模糊铺满 + 完整前景（不裁人物，本机实际部署用法）
        bg = ImageOps.fit(im, (W, H), Image.LANCZOS).filter(
            ImageFilter.GaussianBlur(max(W, H) // 30))
        bg = ImageEnhance.Brightness(bg).enhance(0.82)
        bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    # 彩屏机型（如 ColorSoft 2024）保留 RGB；其余默认转 8-bit 灰度。
    if color:
        if boost:
            # 彩屏增艳：Kaleido 3 只有 4096 色（16 级/通道）、彩色 150ppi，滤光片让整体发灰。
            # 先按面板特性反着补偿（提饱和 + 微提对比），再用 4×4 Bayer 抖动降到 16 级/通道，
            # 避免面板二次量化出现色带。Pillow 的 quantize 上限是 256 色，所以用 16 级 LUT 实现。
            bg = ImageEnhance.Color(bg).enhance(1.35)
            bg = ImageEnhance.Contrast(bg).enhance(1.06)
            bg = _bayer_quantize(bg, levels=16)
        bg.save(out, "PNG", optimize=True)
    else:
        bg.convert("L").save(out, "PNG", optimize=True)


if __name__ == "__main__":
    argv = sys.argv[1:]
    color = "--color" in argv
    contain = "--contain" in argv
    boost = "--color-boost" in argv
    argv = [a for a in argv if a not in ("--color", "--contain", "--color-boost")]
    if len(argv) not in (2, 3):
        print("usage: to-kindle-screensaver.py <src> <out.png> [WxH] [--color] [--contain] [--color-boost]",
              file=sys.stderr)
        raise SystemExit(1)
    size = DEFAULT
    if len(argv) == 3:
        try:
            parts = argv[2].lower().split("x", 1)
            if len(parts) != 2:
                raise ValueError
            w, h = int(parts[0]), int(parts[1])
            if not (MIN_DIM <= w <= MAX_DIM and MIN_DIM <= h <= MAX_DIM):
                raise ValueError
            size = (w, h)
        except ValueError:
            print("尺寸格式应为 宽x高，各在 %d-%d 之间，例如 1072x1448" % (MIN_DIM, MAX_DIM), file=sys.stderr)
            raise SystemExit(1)
    convert(argv[0], argv[1], size, color, contain, boost)
