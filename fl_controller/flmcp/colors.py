"""Colors as "#RRGGBB"; FL keeps them as the number 0xRRGGBB."""

import re


def hex_color(color):
    return f"#{color & 0xFFFFFF:06x}"  # FL returns negative numbers too


def rgb(text):
    if not re.fullmatch("#[0-9a-fA-F]{6}", text):
        raise ValueError(f'color must be "#RRGGBB", got {text!r}')
    return int(text[1:], 16)
