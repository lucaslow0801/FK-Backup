"""
AutoBackup Tool - Windows CLI Version
Backs up folders as zip files on a schedule (daily/weekly).
Supports restore to any PC.
"""

import os
import sys
import json
import zipfile
import shutil
import logging
import argparse
import hashlib
from datetime import datetime, timedelta
from pathlib import Path


# ── Paths ────────────────────────────────────────────────────────────────────
CONFIG_FILE = Path(os.environ.get("APPDATA", ".")) / "AutoBackup" / "config.json"
LOG_FILE    = Path(os.environ.get("APPDATA", ".")) / "AutoBackup" / "backup.log"

CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("autobackup")


# ── Config helpers ───────────────────────────────────────────────────────────
DEFAULT_CONFIG = {
    "source":      "",
    "destination": "",
    "schedule":    "daily",      # "daily" | "weekly"
    "time":        "02:00",      # HH:MM  (24-hour)
    "weekday":     "monday",     # used when schedule == "weekly"
    "keep":        7,            # how many zip files to keep
}

def load_config() -> dict:
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg = json.load(f)
        # fill in any missing keys from defaults
        return {**DEFAULT_CONFIG, **cfg}
    return dict(DEFAULT_CONFIG)

def save_config(cfg: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    log.info(f"Config saved → {CONFIG_FILE}")


# ── Backup logic ─────────────────────────────────────────────────────────────
def make_zip_name(source: str) -> str:
    folder_name = Path(source).name or "backup"
    timestamp   = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{folder_name}_{timestamp}.zip"

def create_backup(source: str, destination: str) -> Path:
    src  = Path(source)
    dest = Path(destination)

    if not src.exists():
        raise FileNotFoundError(f"Source not found: {src}")
    dest.mkdir(parents=True, exist_ok=True)

    zip_name = make_zip_name(source)
    zip_path = dest / zip_name

    log.info(f"Starting backup: {src} → {zip_path}")
    file_count = 0

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        if src.is_file():
            zf.write(src, src.name)
            file_count = 1
        else:
            for item in src.rglob("*"):
                if item.is_file():
                    arcname = item.relative_to(src.parent)
                    zf.write(item, arcname)
                    file_count += 1

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    log.info(f"Backup complete: {file_count} files, {size_mb:.2f} MB → {zip_path.name}")
    return zip_path

def prune_old_backups(destination: str, source: str, keep: int):
    dest        = Path(destination)
    folder_name = Path(source).name or "backup"

    zips = sorted(dest.glob(f"{folder_name}_*.zip"))
    to_delete = zips[: max(0, len(zips) - keep)]
    for z in to_delete:
        z.unlink()
        log.info(f"Pruned old backup: {z.name}")

def checksum(zip_path: Path) -> str:
    h = hashlib.sha256()
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ── Restore logic ────────────────────────────────────────────────────────────
def restore_backup(zip_path: str, restore_to: str):
    zp = Path(zip_path)
    rt = Path(restore_to)

    if not zp.exists():
        raise FileNotFoundError(f"Zip not found: {zp}")

    rt.mkdir(parents=True, exist_ok=True)
    log.info(f"Restoring {zp.name} → {rt}")

    with zipfile.ZipFile(zp, "r") as zf:
        zf.extractall(rt)

    log.info(f"Restore complete → {rt}")


# ── Scheduler helper ─────────────────────────────────────────────────────────
def seconds_until_next_run(schedule: str, time_str: str, weekday: str) -> float:
    """Return seconds until the next scheduled run."""
    now   = datetime.now()
    hh, mm = map(int, time_str.split(":"))
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)

    if schedule == "daily":
        if target <= now:
            target += timedelta(days=1)

    elif schedule == "weekly":
        days_map = {
            "monday": 0, "tuesday": 1, "wednesday": 2,
            "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
        }
        target_wd = days_map.get(weekday.lower(), 0)
        delta     = (target_wd - now.weekday()) % 7
        if delta == 0 and target <= now:
            delta = 7
        target = (now + timedelta(days=delta)).replace(
            hour=hh, minute=mm, second=0, microsecond=0
        )

    return (target - now).total_seconds()


# ── Windows Task Scheduler integration ───────────────────────────────────────
def install_task(schedule: str, time_str: str, weekday: str):
    """Register this script with Windows Task Scheduler."""
    import subprocess

    script = Path(sys.argv[0]).resolve()
    python = Path(sys.executable).resolve()
    task_name = "AutoBackupTool"

    hh, mm = time_str.split(":")
    trigger = f"/sc {schedule.upper()} /st {hh}:{mm}"
    if schedule == "weekly":
        trigger += f" /d {weekday[:3].upper()}"

    cmd = (
        f'schtasks /Create /F /TN "{task_name}" '
        f'{trigger} '
        f'/TR "\\"{python}\\" \\"{script}\\" run"'
    )
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if result.returncode == 0:
        log.info(f"Task Scheduler task '{task_name}' created/updated.")
    else:
        log.error(f"Failed to create task:\n{result.stderr}")

def uninstall_task():
    import subprocess
    result = subprocess.run(
        'schtasks /Delete /F /TN "AutoBackupTool"',
        shell=True, capture_output=True, text=True
    )
    if result.returncode == 0:
        log.info("Task Scheduler task removed.")
    else:
        log.error(f"Could not remove task:\n{result.stderr}")


# ── CLI commands ──────────────────────────────────────────────────────────────
def cmd_config(args):
    cfg = load_config()

    if args.source:      cfg["source"]      = args.source
    if args.destination: cfg["destination"] = args.destination
    if args.schedule:    cfg["schedule"]    = args.schedule
    if args.time:        cfg["time"]        = args.time
    if args.weekday:     cfg["weekday"]     = args.weekday
    if args.keep is not None: cfg["keep"]   = args.keep

    save_config(cfg)
    print("\n── Current config ──────────────────────────")
    for k, v in cfg.items():
        print(f"  {k:<15} {v}")
    print()

def cmd_run(args):
    cfg = load_config()
    if not cfg["source"] or not cfg["destination"]:
        print("ERROR: source and destination are not configured. Run: backup.py config --source ... --destination ...")
        sys.exit(1)

    zip_path = create_backup(cfg["source"], cfg["destination"])
    prune_old_backups(cfg["destination"], cfg["source"], cfg["keep"])

    sha = checksum(zip_path)
    log.info(f"SHA-256: {sha}")

def cmd_restore(args):
    restore_backup(args.zip, args.to)

def cmd_list(args):
    cfg  = load_config()
    dest = Path(cfg["destination"])
    folder_name = Path(cfg["source"]).name or "backup"

    zips = sorted(dest.glob(f"{folder_name}_*.zip"), reverse=True)
    if not zips:
        print("No backups found.")
        return

    print(f"\n── Backups in {dest} ───────────────────────")
    for i, z in enumerate(zips, 1):
        size_mb = z.stat().st_size / (1024 * 1024)
        print(f"  [{i}] {z.name}  ({size_mb:.2f} MB)")
    print()

def cmd_install(args):
    cfg = load_config()
    install_task(cfg["schedule"], cfg["time"], cfg["weekday"])

def cmd_uninstall(args):
    uninstall_task()

def cmd_status(args):
    cfg = load_config()
    print("\n── AutoBackup Status ───────────────────────")
    for k, v in cfg.items():
        print(f"  {k:<15} {v}")

    if cfg["source"] and cfg["destination"]:
        secs = seconds_until_next_run(cfg["schedule"], cfg["time"], cfg["weekday"])
        h, rem = divmod(int(secs), 3600)
        m, s   = divmod(rem, 60)
        print(f"\n  Next run in    {h}h {m}m {s}s")

    print(f"  Log file       {LOG_FILE}")
    print()


# ── Entry point ───────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        prog="backup",
        description="AutoBackup Tool — zip-based backup & restore for Windows",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # config
    p_cfg = sub.add_parser("config", help="Set backup configuration")
    p_cfg.add_argument("--source",      help="Folder/file to back up")
    p_cfg.add_argument("--destination", help="Where to save zip files")
    p_cfg.add_argument("--schedule",    choices=["daily", "weekly"])
    p_cfg.add_argument("--time",        help="Time to run, e.g. 02:00")
    p_cfg.add_argument("--weekday",     help="Day for weekly schedule, e.g. monday")
    p_cfg.add_argument("--keep",        type=int, help="Number of zips to keep")
    p_cfg.set_defaults(func=cmd_config)

    # run
    p_run = sub.add_parser("run", help="Run backup now")
    p_run.set_defaults(func=cmd_run)

    # restore
    p_res = sub.add_parser("restore", help="Restore a backup zip")
    p_res.add_argument("zip", help="Path to the .zip backup file")
    p_res.add_argument("to",  help="Folder to restore files into")
    p_res.set_defaults(func=cmd_restore)

    # list
    p_lst = sub.add_parser("list", help="List available backups")
    p_lst.set_defaults(func=cmd_list)

    # install / uninstall (Task Scheduler)
    p_ins = sub.add_parser("install",   help="Register with Windows Task Scheduler")
    p_ins.set_defaults(func=cmd_install)
    p_uni = sub.add_parser("uninstall", help="Remove from Windows Task Scheduler")
    p_uni.set_defaults(func=cmd_uninstall)

    # status
    p_sts = sub.add_parser("status", help="Show current config and next run time")
    p_sts.set_defaults(func=cmd_status)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
