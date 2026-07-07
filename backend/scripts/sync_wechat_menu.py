from __future__ import annotations

import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.wechat.service import build_custom_menu, fetch_custom_menu, publish_custom_menu


def main() -> int:
    print("Publishing WeChat custom menu...")
    print(json.dumps(build_custom_menu(), ensure_ascii=False, indent=2))
    publish_custom_menu()
    current_menu = fetch_custom_menu()
    print("Current WeChat menu:")
    print(json.dumps(current_menu, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
