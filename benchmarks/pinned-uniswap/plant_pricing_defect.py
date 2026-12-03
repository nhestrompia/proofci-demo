#!/usr/bin/env python3
import sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text()
old = "return { floorPriceX96: rawFloorPriceX96 - (rawFloorPriceX96 % tickSpacing), tickSpacing }"
new = "return { floorPriceX96: rawFloorPriceX96 - (rawFloorPriceX96 % tickSpacing) + tickSpacing, tickSpacing }"
if text.count(old) != 1:
    raise SystemExit(f"expected exactly one pricing expression in {path}")
path.write_text(text.replace(old, new))
