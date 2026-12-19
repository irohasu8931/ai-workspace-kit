"""月曜から日曜までの指摘と前週までの共通候補を表示する。"""

import argparse
from datetime import date, timedelta
import sys

# 配布フォルダにインポート時のキャッシュを作らない。
sys.dont_write_bytecode = True
from feedback import memory_files, state, workspace_argument, workspace_lock, workspace_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=workspace_argument, required=True)
    parser.add_argument("--week-of", type=date.fromisoformat, default=date.today(),
                        help="対象週の日付を YYYY-MM-DD で指定")
    args = parser.parse_args()
    try:
        workspace = workspace_path(args.workspace)
        with workspace_lock(workspace):
            records, duplicates, approved = state(*memory_files(workspace))
        monday = args.week_of - timedelta(days=args.week_of.weekday())
        sunday = monday + timedelta(days=6)
    except (OSError, RuntimeError, ValueError, OverflowError) as error:
        parser.exit(1, f"{error}\n")

    def print_record(entry):
        entry_id = entry["id"]
        if entry_id in duplicates:
            status = f"重複 → {duplicates[entry_id]}"
        elif entry_id in approved:
            status = "反映済み"
        elif entry["project"]:
            status = f"案件: {entry['project']}"
        else:
            status = "共通の承認待ち"
        print(f"- {entry_id} [{status}] {entry['condition']}")
        print(f"  再発防止: {entry['prevention']}")
        print(f"  次回の確認: {entry['check']}")

    print(f"{monday} 〜 {sunday} に記録した指摘")
    weekly = [entry for entry in records.values()
              if monday.isoformat() <= entry["date"] <= sunday.isoformat()]
    for entry in weekly:
        print_record(entry)
    if not weekly:
        print("対象なし")

    print("\n対象週より前の共通の承認待ち")
    backlog = [
        entry for entry_id, entry in records.items()
        if entry["date"] < monday.isoformat() and not entry["project"]
        and entry_id not in duplicates and entry_id not in approved
    ]
    for entry in backlog:
        print_record(entry)
    if not backlog:
        print("対象なし")


if __name__ == "__main__":
    main()
