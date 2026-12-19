"""ワークスペースの指摘を記録し、承認した共通項目を反映する。"""

import argparse
from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4


KIT = Path(__file__).resolve().parents[1]
TEMPLATES = ("preferences.md", "feedback.md", "current.md")
MARKER = re.compile(r"^<!-- workspace-kit (\{.*\}) -->$", re.MULTILINE)
FIELDS = ("project", "condition", "prevention", "check")


def workspace_argument(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("ワークスペースのフォルダを指定してください。")
    return Path(value)


def workspace_path(value):
    workspace = value.expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("ワークスペースに既存のフォルダを指定してください。")
    if workspace.is_relative_to(KIT):
        raise ValueError("配布フォルダの外にあるワークスペースを指定してください。")
    return workspace


def local_path(workspace, relative):
    path = workspace / relative
    resolved = path.resolve()
    if not resolved.is_relative_to(workspace) or resolved.is_relative_to(KIT):
        raise ValueError(f"{relative} の参照先がワークスペースの対象範囲外です。")
    if path != resolved or path.is_symlink():
        raise ValueError(f"{relative} のリンク先には書き込めません。")
    if path.is_file() and path.stat().st_nlink > 1:
        raise ValueError(f"{relative} にハードリンクされたファイルは使えません。")
    return path


@contextmanager
def workspace_lock(workspace):
    lock = local_path(workspace, ".ai-workspace-kit.lock")
    try:
        handle = lock.open("x")
    except FileExistsError as error:
        raise ValueError("別の操作が実行中か、前回のロックが残っています。") from error
    try:
        with handle:
            yield
    finally:
        lock.unlink()


def initialize(workspace, with_agents):
    sources = [Path("Memory") / filename for filename in TEMPLATES]
    if with_agents:
        sources.append(Path("AGENTS.md"))
    paths = [(source, local_path(workspace, source)) for source in sources]
    local_path(workspace, "Memory").mkdir(exist_ok=True)
    for source, target in paths:
        contents = (KIT / source).read_bytes()
        try:
            with target.open("xb") as new_file:
                new_file.write(contents)
        except FileExistsError:
            if not target.is_file():
                raise ValueError(f"{source.as_posix()} に通常のファイルが必要です。")
            print(f"既存: {source.as_posix()}")
        else:
            print(f"作成: {source.as_posix()}")


def memory_files(workspace):
    files = [local_path(workspace, Path("Memory") / name)
             for name in ("feedback.md", "preferences.md")]
    if not all(path.is_file() for path in files):
        raise ValueError("先に init で記録ファイルを初期化してください。")
    return files


def marker(event):
    encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    encoded = encoded.replace("<", r"\u003c").replace(">", r"\u003e")
    return f"<!-- workspace-kit {encoded} -->"


def events(path):
    contents = path.read_text(encoding="utf-8-sig")
    return [json.loads(match.group(1)) for match in MARKER.finditer(contents)]


def add_entry(path, contents, event):
    existing = path.read_bytes()
    existing.decode("utf-8-sig")
    newline = "\r\n" if b"\r\n" in existing else "\n"
    entry = "\n\n" + contents + "\n\n" + marker(event) + "\n"
    payload = entry.replace("\n", newline).encode("utf-8")
    with path.open("r+b") as output:
        if os.fstat(output.fileno()).st_nlink > 1:
            raise ValueError(f"{path.name} にハードリンクされたファイルは使えません。")
        if output.read() != existing:
            raise ValueError(f"{path.name} が編集中に変更されました。内容を確認してください。")
        try:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        except OSError:
            output.seek(len(existing))
            output.truncate()
            raise


def one_line(value):
    cleaned = " ".join(value.split())
    if not cleaned or not cleaned.isprintable():
        raise argparse.ArgumentTypeError("空欄や制御文字を除いた文を指定してください。")
    return cleaned


def markdown(value):
    return re.sub(r"([\\`*_{}\[\]()<>#+!|&])", r"\\\1", value)


def rule_text(entry):
    return "\n".join(
        f"- {label}　{markdown(entry[key])}"
        for key, label in (
            ("condition", "適用条件"),
            ("prevention", "再発防止"),
            ("check", "次回の確認"),
        )
    )


def state(feedback, preferences):
    log = events(feedback)
    records = {event["id"]: event for event in log if event["kind"] == "record"}
    duplicates = {
        event["id"]: event["into"] for event in log if event["kind"] == "merge"
    }
    approved = {
        event["id"] for event in events(preferences) if event["kind"] == "approve"
    }
    return records, duplicates, approved


def record(args, feedback, records):
    fields = {key: getattr(args, key) for key in FIELDS}
    for entry in records.values():
        if all(entry[key] == value for key, value in fields.items()):
            print(f"記録済み: {entry['id']}")
            return
    entry_id = uuid4().hex[:12]
    while entry_id in records:
        entry_id = uuid4().hex[:12]
    today = date.today().isoformat()
    scope = markdown(args.project) if args.project else "共通"
    entry = {"kind": "record", "id": entry_id, "date": today, **fields}
    add_entry(feedback, f"## {entry_id}　{today}\n\n対象　{scope}\n\n{rule_text(entry)}", entry)
    print(f"記録: {entry_id}")


def change(args, feedback, preferences, records, duplicates, approved):
    entry_id = args.id
    if entry_id not in records:
        raise ValueError("指定した記録が見つかりません。")
    if entry_id in duplicates:
        raise ValueError(f"重複として整理済みです。参照先は {duplicates[entry_id]} です。")
    entry = records[entry_id]
    event = {"kind": args.command, "id": entry_id, "date": date.today().isoformat()}
    if args.command == "merge":
        target = records.get(args.into)
        if entry_id in approved:
            raise ValueError("反映済みの項目はまとめられません。")
        if target is None or args.into == entry_id or args.into in duplicates:
            raise ValueError("整理先に別の有効な記録を指定してください。")
        if target["project"] != entry["project"]:
            raise ValueError("共通と案件、または別案件の記録はまとめられません。")
        event["into"] = args.into
        add_entry(feedback, f"- {event['date']}　{entry_id} を {args.into} の重複として整理", event)
        print(f"整理: {entry_id} → {args.into}")
        return
    if entry["project"]:
        raise ValueError("案件固有の項目は案件の context.md や status.md に反映してください。")
    if entry_id in approved:
        print(f"反映済み: {entry_id}")
        return
    add_entry(preferences, f"## {entry_id}　{event['date']} 承認\n\n{rule_text(entry)}", event)
    print(f"反映: {entry_id}")


def parser_for_commands():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=workspace_argument, required=True,
                        help="利用する既存フォルダ")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="不足しているひな形を初期化")
    init.add_argument("--with-agents", action="store_true", help="AGENTS.md も新規作成")
    new = commands.add_parser("record", help="指摘を記録")
    new.add_argument("--project", type=one_line, help="案件固有の場合の案件名")
    new.add_argument("--condition", type=one_line, required=True, help="適用条件")
    new.add_argument("--prevention", type=one_line, required=True, help="再発防止")
    new.add_argument("--check", type=one_line, required=True, help="次回の確認")
    merge = commands.add_parser("merge", help="確認済みの重複を整理")
    merge.add_argument("id")
    merge.add_argument("--into", required=True, help="残す項目のID")
    approve = commands.add_parser("approve", help="承認した共通の指摘を好みに反映")
    approve.add_argument("id")
    return parser


def main():
    parser = parser_for_commands()
    args = parser.parse_args()
    try:
        workspace = workspace_path(args.workspace)
        with workspace_lock(workspace):
            if args.command == "init":
                initialize(workspace, args.with_agents)
            else:
                feedback, preferences = memory_files(workspace)
                records, duplicates, approved = state(feedback, preferences)
                if args.command == "record":
                    record(args, feedback, records)
                else:
                    change(args, feedback, preferences, records, duplicates, approved)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
