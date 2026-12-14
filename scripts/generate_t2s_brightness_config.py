#!/usr/bin/env python3
from __future__ import annotations
"""
Generate Galaxy S21+ (t2s) calibrated brightness XML tables for ColorOS 17:
  1. magisk-module-coloros17-s21plus-t2s/system/system_ext/etc/display_brightness_config_default.xml
     - 10,240 <level> entries (0..8191 SDR = 2..500 nits, 8192..10239 HBM = 500..900 nits)
     - Panel backlight 0..4095 mapped proportionally so 4095/4095 * 459 = 459 (900 nits)
       and 2275/4095 * 459 = 255 exact (500 nits SDR peak) with alpha=0 Light HAL patch.
     - nits[20] - nits[10] < 1.0f so OplusDisplayBrightnessModel selects ExponentModel.
  2. magisk-module-coloros17-s21plus-t2s/system/etc/t2s/multimedia_display_brightness_config.xml
     - Indoor comfort targets for ColorOS expressiveness; preserve the t2s HBM curve.
"""

import bisect
import os
import xml.etree.ElementTree as ET

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T2S_CONFIG_XML = os.path.join(
    REPO_ROOT, "magisk-module-coloros17-s21plus-t2s/overlay-source-t2s/res/values/config.xml"
)
OUT_DEFAULT_XML = os.path.join(
    REPO_ROOT, "magisk-module-coloros17-s21plus-t2s/system/system_ext/etc/display_brightness_config_default.xml"
)
OUT_MM_XML = os.path.join(
    REPO_ROOT, "magisk-module-coloros17-s21plus-t2s/system/etc/t2s/multimedia_display_brightness_config.xml"
)

# Keep the dark endpoint. At minimum panel brightness the room measured
# 18-20 lux; the user's comfortable setting was about 147 nits. Do not
# bake the sensor hub's screen-on under-reading into the panel calibration.
T2S_SDR_LUX_CURVE = [
    (0, 13.0),
    (1, 28.0),
    (2, 43.0),
    (3, 57.0),
    (4, 69.0),
    (5, 80.0),
    (10, 116.0),
    (15, 137.0),
    (18, 147.0),
    (20, 151.0),
    (25, 156.0),
    (50, 168.0),
    (100, 182.0),
    (300, 210.0),
    (500, 236.0),
    (1000, 305.0),
    (2000, 450.0),
    (3000, 500.0),
]

T2S_HBM_LUX_CURVE = [
    (3000, 545.0),
    (4000, 590.0),
    (5000, 635.0),
    (6000, 680.0),
    (7000, 725.0),
    (8000, 770.0),
    (9000, 815.0),
    (10000, 860.0),
    (20000, 900.0),
]


def load_t2s_panel_lut(xml_path: str) -> tuple[list[int], list[float]]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    bl_el = root.find(".//integer-array[@name='config_screenBrightnessBacklight']")
    nit_el = root.find(".//array[@name='config_screenBrightnessNits']")
    assert bl_el is not None and nit_el is not None, "Missing panel LUT arrays in t2s config.xml"
    bls = [int(x.text.strip()) for x in bl_el.findall("item")]
    nits = [float(x.text.strip()) for x in nit_el.findall("item")]
    assert len(bls) == 460 and len(nits) == 460
    assert bls[0] == 0 and bls[255] == 255 and bls[459] == 459
    assert nits[0] == 2.0 and nits[255] == 500.0 and nits[459] == 900.0
    for i in range(1, len(nits)):
        assert nits[i] > nits[i - 1], f"Non-monotonic t2s nits at {i}: {nits[i-1]} -> {nits[i]}"
    return bls, nits


def interp_nit(hw_float: float, bls: list[int], nits: list[float]) -> float:
    if hw_float <= bls[0]:
        return nits[0]
    if hw_float >= bls[-1]:
        return nits[-1]
    idx = bisect.bisect_right(bls, hw_float) - 1
    x0, x1 = bls[idx], bls[idx + 1]
    y0, y1 = nits[idx], nits[idx + 1]
    frac = (hw_float - x0) / (x1 - x0)
    return y0 + frac * (y1 - y0)


def generate_default_xml(bls: list[int], nits: list[float]) -> str:
    gamma = 1.5
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<root>",
        "    <!-- Calibrated for Samsung Galaxy S21+ (t2s, S6E3HAB 0..459 -> 2..900 nits). -->",
        "    <version>20261213</version>",
        "    <lux_table_mode>3</lux_table_mode>",
        "    <hbm_lux_table_mode>3</hbm_lux_table_mode>",
        '    <brightness_table max="8191" min="222">',
        "        <level>0   ,0   ,0      ,1.00000</level>",
    ]

    prev_bl = 0
    prev_nit = 0.0
    table_check = {}

    for idx in range(1, 10240):
        if idx <= 8191:
            t = (idx - 1) / 8190.0
            # 50% now maps to the previous 60%, with zero offset and slope
            # of the correction at both ends. Map nits and backlight together.
            t += 1.6 * (t * (1.0 - t)) ** 2
            hw = 255.0 * (t ** gamma)
        else:
            t = (idx - 8191) / (10239 - 8191)
            hw = 255.0 + (459.0 - 255.0) * t

        panel_bl = max(1, min(4095, round(hw * 4095.0 / 459.0)))
        if idx == 8191:
            assert panel_bl == 2275, f"Expected exact 2275 at 8191, got {panel_bl}"
        if idx == 10239:
            assert panel_bl == 4095, f"Expected exact 4095 at 10239, got {panel_bl}"

        # Validate what ColorOS parses, including XML rounding.
        nit = round(interp_nit(hw, bls, nits), 5)
        assert panel_bl >= prev_bl, f"panel_bl regressed at {idx}: {prev_bl} -> {panel_bl}"
        assert nit > prev_nit, f"nit not strictly increasing at {idx}: {prev_nit} -> {nit}"
        prev_bl = panel_bl
        prev_nit = nit
        table_check[idx] = (panel_bl, nit)

        lines.append(f"        <level>{idx:<4d},{panel_bl:<4d},{nit:.5f},1.00000</level>")

    assert 158.0 <= table_check[4096][1] <= 160.0, "Unexpected SDR midpoint"
    assert table_check[20][1] - table_check[10][1] < 1.0, (
        "Must keep nits[20] - nits[10] < 1.0f for OplusDisplayBrightnessExponentModel"
    )
    lines.extend(["    </brightness_table>", "</root>", ""])
    print(
        "  [GENERATED] default XML key points:"
        f" idx=10 ({table_check[10][0]}, {table_check[10][1]:.3f}),"
        f" idx=20 ({table_check[20][0]}, {table_check[20][1]:.3f}),"
        f" idx=222 ({table_check[222][0]}, {table_check[222][1]:.3f}),"
        f" idx=4095 ({table_check[4095][0]}, {table_check[4095][1]:.3f}),"
        f" idx=8191 ({table_check[8191][0]}, {table_check[8191][1]:.3f}),"
        f" idx=10239 ({table_check[10239][0]}, {table_check[10239][1]:.3f})"
    )
    return "\n".join(lines)


def generate_multimedia_xml() -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<root>",
        "    <!-- Calibrated for Samsung Galaxy S21+ (t2s) TMD4912 ALS + S6E3HAB panel -->",
        "    <version>20261213</version>",
        "",
        '    <lux_table name="expressiveness">',
    ]
    prev_lux = -1.0
    prev_nit = 0.0
    for lux, nit in T2S_SDR_LUX_CURVE:
        assert lux > prev_lux and nit > prev_nit, (
            f"SDR curve must be strictly increasing: ({prev_lux}, {prev_nit}) -> ({lux}, {nit})"
        )
        prev_lux, prev_nit = lux, nit
        lines.append(f"        <lux>{lux:<6d},{nit:.1f}</lux>")
    lines.extend([
        "    </lux_table>",
        "",
        '    <hbm_lux_table id="-1">',
    ])
    prev_lux = 0.0
    prev_nit = 0.0
    for lux, nit in T2S_HBM_LUX_CURVE:
        assert lux > prev_lux and nit > prev_nit, (
            f"HBM curve must be strictly increasing: ({prev_lux}, {prev_nit}) -> ({lux}, {nit})"
        )
        prev_lux, prev_nit = lux, nit
        lines.append(f"        <lux>{lux:<6d},{nit:.1f}</lux>")
    lines.extend([
        "    </hbm_lux_table>",
        "</root>",
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    bls, nits = load_t2s_panel_lut(T2S_CONFIG_XML)

    # Validate both tables before replacing either module payload.
    default_xml = generate_default_xml(bls, nits)
    multimedia_xml = generate_multimedia_xml()
    os.makedirs(os.path.dirname(OUT_DEFAULT_XML), exist_ok=True)
    with open(OUT_DEFAULT_XML, "w", encoding="utf-8", newline="\n") as f:
        f.write(default_xml)
    print(f"  [WROTE] {OUT_DEFAULT_XML}")

    os.makedirs(os.path.dirname(OUT_MM_XML), exist_ok=True)
    with open(OUT_MM_XML, "w", encoding="utf-8", newline="\n") as f:
        f.write(multimedia_xml)
    print(f"  [WROTE] {OUT_MM_XML}")


if __name__ == "__main__":
    main()
