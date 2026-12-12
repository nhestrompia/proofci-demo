#!/usr/bin/env python3
import sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text()
old = "return (floorPriceX96 * auctionSupply) / Q96"
new = "return (floorPriceX96 * auctionSupply) / Q96 + 1n"
if text.count(old) != 1:
    raise SystemExit(f"expected exactly one requiredCurrencyRaised expression in {path}")
path.write_text(text.replace(old, new))
