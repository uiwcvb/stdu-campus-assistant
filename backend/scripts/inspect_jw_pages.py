from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[2]
PAGES = {
    "grades": ROOT / "docs" / "vision" / "grades.html",
    "schedule": ROOT / "docs" / "vision" / "schedule.html",
    "exam": ROOT / "docs" / "vision" / "exam.html",
    "classroom": ROOT / "docs" / "vision" / "classroom.html",
}


def inspect_page(path: Path) -> dict[str, object]:
    if not path.exists():
        return {"exists": False}
    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="ignore"), "html.parser")
    return {
        "exists": True,
        "tables": len(soup.find_all("table")),
        "forms": len(soup.find_all("form")),
        "inputs": len(soup.find_all("input")),
        "selects": [select.get("id") or select.get("name") or "" for select in soup.find_all("select")],
    }


def main() -> None:
    for name, path in PAGES.items():
        print(name, inspect_page(path))


if __name__ == "__main__":
    main()
