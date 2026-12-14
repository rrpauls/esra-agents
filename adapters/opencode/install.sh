#!/bin/sh
set -eu
umask 077

usage() {
  cat <<'EOF'
Usage: install.sh (--project <dir> | --user) [--profile observational|tactical] [--repair] [--data-dir <dir>]
EOF
}

MODE=""
PROJECT_INPUT=""
PROFILE="observational"
REPAIR=0
DATA_DIR_INPUT=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --project)
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "error: --project requires a directory argument" >&2
        exit 1
      fi
      if [ -n "$MODE" ]; then
        echo "error: specify either --project or --user, not both" >&2
        exit 1
      fi
      MODE="project"
      PROJECT_INPUT=$2
      shift 2
      ;;
    --user)
      if [ -n "$MODE" ]; then
        echo "error: specify either --project or --user, not both" >&2
        exit 1
      fi
      MODE="user"
      shift
      ;;
    --profile)
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "error: --profile requires observational or tactical" >&2
        exit 1
      fi
      PROFILE=$2
      shift 2
      ;;
    --repair)
      REPAIR=1
      shift
      ;;
    --data-dir)
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "error: --data-dir requires a directory argument" >&2
        exit 1
      fi
      DATA_DIR_INPUT=$2
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [ -z "$MODE" ]; then
  echo "error: must specify --project <dir> or --user" >&2
  usage >&2
  exit 1
fi

case "$PROFILE" in
  observational|tactical) ;;
  *)
    echo "error: invalid profile '$PROFILE' (expected observational or tactical)" >&2
    exit 1
    ;;
esac

check_path() {
  checked=$1
  while [ "$checked" != / ] && [ "$checked" != . ]; do
    if [ -L "$checked" ]; then
      case "$checked" in
        /tmp|/var|/etc)
          if [ "$(uname -s)" != Darwin ] || { [ "$(readlink "$checked")" != "/private$checked" ] && [ "$(readlink "$checked")" != "private$checked" ]; }; then
            echo "error: refusing symlinked path: $checked" >&2
            exit 1
          fi ;;
        *) echo "error: refusing symlinked path: $checked" >&2; exit 1 ;;
      esac
    fi
    checked=$(dirname -- "$checked")
  done
}

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -d "$SCRIPT_DIR/runtime" ] && [ -d "$SCRIPT_DIR/skills" ]; then
  DEFAULT_PACKAGE_ROOT=$SCRIPT_DIR
else
  DEFAULT_PACKAGE_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
fi
PACKAGE_ROOT=${ESRA_PACKAGE_ROOT:-"$DEFAULT_PACKAGE_ROOT"}
check_path "$PACKAGE_ROOT"

ADAPTER_DIR="$PACKAGE_ROOT/adapters/opencode"
for required in \
  "$ADAPTER_DIR/plugin.js" \
  "$ADAPTER_DIR/adapter.json" \
  "$ADAPTER_DIR/joker-config.example.json" \
  "$PACKAGE_ROOT/runtime/esra_paths.py" \
  "$PACKAGE_ROOT/runtime/esra_hook.py" \
  "$PACKAGE_ROOT/runtime/esra_joker.py" \
  "$PACKAGE_ROOT/skills" \
  "$PACKAGE_ROOT/VERSION"; do
  if [ ! -e "$required" ]; then
    echo "error: missing OpenCode package input: $required" >&2
    exit 1
  fi
done

if find "$ADAPTER_DIR" "$PACKAGE_ROOT/runtime" "$PACKAGE_ROOT/skills" "$PACKAGE_ROOT/VERSION" -type l -print -quit | grep -q .; then
  echo "error: refusing an installer source containing symlinks" >&2
  exit 1
fi

if [ "$MODE" = "project" ]; then
  check_path "$PROJECT_INPUT"
  if [ ! -d "$PROJECT_INPUT" ]; then
    echo "error: project directory does not exist: $PROJECT_INPUT" >&2
    exit 1
  fi
  PROJECT_DIR=$(CDPATH= cd -- "$PROJECT_INPUT" && pwd)
  check_path "$PROJECT_DIR"
  OPENCODE_ROOT="$PROJECT_DIR/.opencode"
else
  if [ -n "${OPENCODE_CONFIG_HOME:-}" ]; then
    OPENCODE_ROOT="$OPENCODE_CONFIG_HOME"
  elif [ -n "${XDG_CONFIG_HOME:-}" ]; then
    OPENCODE_ROOT="$XDG_CONFIG_HOME/opencode"
  else
    OPENCODE_ROOT="$HOME/.config/opencode"
  fi
  case "$OPENCODE_ROOT" in
    /*) ;;
    *) OPENCODE_ROOT="$(pwd)/$OPENCODE_ROOT" ;;
  esac
fi

PLUGIN_DIR="$OPENCODE_ROOT/plugin"
PLUGIN_DEST="$PLUGIN_DIR/esra-agents.js"
RUNTIME_DEST="$OPENCODE_ROOT/esra-runtime"
SKILLS_BASE="$OPENCODE_ROOT/skills"

check_path "$OPENCODE_ROOT"
check_path "$PLUGIN_DIR"
check_path "$PLUGIN_DEST"
check_path "$RUNTIME_DEST"
check_path "$SKILLS_BASE"

if [ "$REPAIR" -eq 0 ]; then
  for existing in "$PLUGIN_DEST" "$RUNTIME_DEST"; do
    if [ -e "$existing" ] || [ -L "$existing" ]; then
      echo "error: target already exists: $existing" >&2
      echo "Remove or move it explicitly before reinstalling (or pass --repair)." >&2
      exit 1
    fi
  done
  for skill_dir in "$PACKAGE_ROOT"/skills/esra-*; do
    [ -d "$skill_dir" ] || continue
    skill_name=$(basename -- "$skill_dir")
    check_path "$SKILLS_BASE/$skill_name"
    if [ -e "$SKILLS_BASE/$skill_name" ] || [ -L "$SKILLS_BASE/$skill_name" ]; then
      echo "error: skill already exists: $SKILLS_BASE/$skill_name" >&2
      echo "Remove or move it explicitly before reinstalling (or pass --repair)." >&2
      exit 1
    fi
  done
fi

if [ -n "$DATA_DIR_INPUT" ]; then
  case "$DATA_DIR_INPUT" in
    /*) DATA_DIR="$DATA_DIR_INPUT" ;;
    *) DATA_DIR="$(pwd)/$DATA_DIR_INPUT" ;;
  esac
elif [ -n "${ESRA_DATA_DIR:-}" ]; then
  case "$ESRA_DATA_DIR" in
    /*) DATA_DIR="$ESRA_DATA_DIR" ;;
    *) DATA_DIR="$(pwd)/$ESRA_DATA_DIR" ;;
  esac
elif [ "$MODE" = "user" ] && [ -n "${OPENCODE_PLUGIN_DATA:-}" ]; then
  case "$OPENCODE_PLUGIN_DATA" in
    /*) DATA_DIR="$OPENCODE_PLUGIN_DATA" ;;
    *) DATA_DIR="$(pwd)/$OPENCODE_PLUGIN_DATA" ;;
  esac
else
  DATA_DIR="$OPENCODE_ROOT/esra"
fi
check_path "$DATA_DIR"

python3 -I - \
  "$PACKAGE_ROOT" \
  "$ADAPTER_DIR/plugin.js" \
  "$ADAPTER_DIR/joker-config.example.json" \
  "$OPENCODE_ROOT" \
  "$PLUGIN_DIR" \
  "$PLUGIN_DEST" \
  "$RUNTIME_DEST" \
  "$SKILLS_BASE" \
  "$REPAIR" \
  "$PROFILE" \
  "$DATA_DIR" <<'PY'
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

(
    package_root_raw,
    plugin_src_raw,
    joker_example_raw,
    opencode_root_raw,
    plugin_dir_raw,
    plugin_dest_raw,
    runtime_dest_raw,
    skills_base_raw,
    repair_raw,
    profile,
    data_dir_raw,
) = sys.argv[1:]

package_root = Path(os.path.abspath(package_root_raw))
sys.path.insert(0, str(package_root / "runtime"))
from esra_paths import refuse_symlink, secure_dir, secure_open  # noqa: E402

repair = repair_raw == "1"
plugin_src = Path(os.path.abspath(plugin_src_raw))
joker_example = Path(os.path.abspath(joker_example_raw))
opencode_root = Path(os.path.abspath(opencode_root_raw))
plugin_dir = Path(os.path.abspath(plugin_dir_raw))
plugin_dest = Path(os.path.abspath(plugin_dest_raw))
runtime_dest = Path(os.path.abspath(runtime_dest_raw))
skills_base = Path(os.path.abspath(skills_base_raw))
data_dir = Path(os.path.abspath(data_dir_raw))


def verify_regular_source(path: Path) -> bytes:
    fd = secure_open(path, os.O_RDONLY)
    try:
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read()
    finally:
        os.close(fd)


def verify_tree_clean(root: Path) -> None:
    refuse_symlink(root)
    if not root.exists():
        return
    if not root.is_dir():
        raise ValueError(f"expected directory at {root}")
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        refuse_symlink(current)
        for name in [*dirnames, *filenames]:
            entry = current / name
            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                raise ValueError(f"refusing symlinked path: {entry}")
        for name in filenames:
            entry = current / name
            info = os.lstat(entry)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(f"refusing non-regular or hardlinked file: {entry}")


def validate_existing_regular(dst: Path) -> None:
    refuse_symlink(dst)
    if dst.exists() or dst.is_symlink():
        info = os.lstat(dst)
        if dst.is_dir():
            raise ValueError(f"expected file destination, found directory: {dst}")
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"refusing non-regular or hardlinked file: {dst}")


def ensure_owned_dir(path: Path) -> Path:
    refuse_symlink(path)
    if path.exists() and not path.is_dir():
        if not repair:
            raise ValueError(f"expected directory, found non-directory: {path}")
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"refusing non-regular or hardlinked file: {path}")
        path.unlink()
    return secure_dir(path)


def write_bytes_atomic(dst: Path, data: bytes, mode: int = 0o600) -> None:
    validate_existing_regular(dst)
    ensure_owned_dir(dst.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", dir=dst.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb", closefd=False) as handle:
            handle.write(data)
        os.close(fd)
        fd = -1
        os.replace(tmp_name, dst)
    finally:
        if fd != -1:
            os.close(fd)
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def copy_file_atomic(src: Path, dst: Path, mode: int = 0o600) -> None:
    write_bytes_atomic(dst, verify_regular_source(src), mode=mode)


def write_json_atomic(dst: Path, payload: dict, mode: int = 0o600) -> None:
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    write_bytes_atomic(dst, encoded, mode=mode)


def copy_tree_clean(src: Path, dst: Path) -> None:
    verify_tree_clean(src)
    ensure_owned_dir(dst)
    expected_files: set[Path] = set()
    for item in sorted(src.rglob("*")):
        if "__pycache__" in item.parts or item.suffix == ".pyc":
            continue
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_dir():
            ensure_owned_dir(target)
        elif item.is_file():
            ensure_owned_dir(target.parent)
            mode = 0o700 if (item.suffix == ".sh" or os.access(item, os.X_OK)) else 0o600
            copy_file_atomic(item, target, mode=mode)
            expected_files.add(rel)
    for existing in sorted(dst.rglob("*"), reverse=True):
        refuse_symlink(existing)
        rel = existing.relative_to(dst)
        if existing.is_file() and rel not in expected_files:
            info = os.lstat(existing)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(f"refusing non-regular or hardlinked file: {existing}")
            existing.unlink()
        elif existing.is_dir():
            if existing.name == "__pycache__":
                shutil.rmtree(existing)
            elif not any(existing.iterdir()) and not (src / rel).is_dir():
                existing.rmdir()


def ensure_disjoint_data_dir(target: Path, managed_paths: list[Path]) -> None:
    resolved_target = Path(os.path.realpath(target))
    for managed in managed_paths:
        resolved_managed = Path(os.path.realpath(managed))
        if (
            resolved_target == resolved_managed
            or resolved_target.is_relative_to(resolved_managed)
            or resolved_managed.is_relative_to(resolved_target)
        ):
            raise ValueError(
                f"refusing --data-dir {target}: overlaps managed ESRA installation path {managed}"
            )


ensure_disjoint_data_dir(data_dir, [plugin_dir, runtime_dest, skills_base])

for directory in (opencode_root, plugin_dir, runtime_dest, skills_base):
    ensure_owned_dir(directory)

copy_file_atomic(plugin_src, plugin_dest, mode=0o600)
copy_tree_clean(package_root / "runtime", runtime_dest)
write_json_atomic(
    runtime_dest / "esra-profile.json",
    {"profile": profile, "data_dir": str(data_dir)},
    mode=0o600,
)

skills_src = package_root / "skills"
verify_tree_clean(skills_src)
for skill_dir in sorted(skills_src.glob("esra-*")):
    if skill_dir.is_dir():
        copy_tree_clean(skill_dir, skills_base / skill_dir.name)

# Create/secure only ESRA-owned data directory and files; never chmod pre-existing parent dirs.
secure_dir(data_dir)
joker_dir = data_dir / "joker"
if joker_dir.exists() or joker_dir.is_symlink():
    refuse_symlink(joker_dir)
    if joker_dir.is_dir():
        secure_dir(joker_dir)
    else:
        raise ValueError(f"expected directory at {joker_dir}")

config_dest = data_dir / "joker-config.json"
if config_dest.exists() or config_dest.is_symlink():
    fd = secure_open(config_dest, os.O_RDONLY)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
elif profile == "tactical":
    example_bytes = verify_regular_source(joker_example)
    fd = secure_open(config_dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode=0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=False) as handle:
            handle.write(example_bytes)
    finally:
        os.close(fd)
PY

echo "Installed ESRA Agents ($PROFILE) for OpenCode in $OPENCODE_ROOT"
echo "Plugin entrypoint: $PLUGIN_DEST"
echo "ESRA data directory: $DATA_DIR"
