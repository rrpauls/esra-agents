#!/bin/sh
set -eu
umask 077

usage() {
  cat <<'EOF'
Usage: install.sh [--user | --project <dir>] [--profile observational|tactical] [--repair] [--data-dir <dir>]
EOF
}

MODE="user"
MODE_SET=0
PROJECT_INPUT=""
PROFILE="observational"
REPAIR=0
DATA_DIR_INPUT=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --user)
      if [ "$MODE_SET" -eq 1 ]; then
        echo "error: specify either --project or --user, not both" >&2
        exit 1
      fi
      MODE="user"
      MODE_SET=1
      shift
      ;;
    --project)
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "error: --project requires a directory argument" >&2
        exit 1
      fi
      if [ "$MODE_SET" -eq 1 ]; then
        echo "error: specify either --project or --user, not both" >&2
        exit 1
      fi
      MODE="project"
      MODE_SET=1
      PROJECT_INPUT=$2
      shift 2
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

if [ -e "$PACKAGE_ROOT/plugin.yaml" ] && [ -e "$PACKAGE_ROOT/__init__.py" ] && [ -e "$PACKAGE_ROOT/review_wakeup.py" ]; then
  PLUGIN_MANIFEST_SRC="$PACKAGE_ROOT/plugin.yaml"
  PLUGIN_INIT_SRC="$PACKAGE_ROOT/__init__.py"
  PLUGIN_WAKEUP_SRC="$PACKAGE_ROOT/review_wakeup.py"
else
  PLUGIN_MANIFEST_SRC="$PACKAGE_ROOT/adapters/hermes/plugin/plugin.yaml"
  PLUGIN_INIT_SRC="$PACKAGE_ROOT/adapters/hermes/plugin/__init__.py"
  PLUGIN_WAKEUP_SRC="$PACKAGE_ROOT/adapters/hermes/plugin/review_wakeup.py"
fi
JOKER_EXAMPLE_SRC="$PACKAGE_ROOT/adapters/hermes/joker-config.example.json"

for required in \
  "$PLUGIN_MANIFEST_SRC" \
  "$PLUGIN_INIT_SRC" \
  "$PLUGIN_WAKEUP_SRC" \
  "$PACKAGE_ROOT/esra-conformance.json" \
  "$PACKAGE_ROOT/VERSION" \
  "$PACKAGE_ROOT/runtime" \
  "$PACKAGE_ROOT/skills"; do
  if [ ! -e "$required" ]; then
    echo "error: missing Hermes package input: $required" >&2
    exit 1
  fi
done

if [ "$PROFILE" = "tactical" ] && [ ! -e "$JOKER_EXAMPLE_SRC" ]; then
  echo "error: missing Hermes package input: $JOKER_EXAMPLE_SRC" >&2
  exit 1
fi

if find \
  "$PLUGIN_MANIFEST_SRC" \
  "$PLUGIN_INIT_SRC" \
  "$PLUGIN_WAKEUP_SRC" \
  "$PACKAGE_ROOT/esra-conformance.json" \
  "$PACKAGE_ROOT/VERSION" \
  "$PACKAGE_ROOT/runtime" \
  "$PACKAGE_ROOT/skills" \
  -type l -print -quit | grep -q .; then
  echo "error: refusing an installer source containing symlinks" >&2
  exit 1
fi
if [ -L "$JOKER_EXAMPLE_SRC" ]; then
  echo "error: refusing symlinked joker-config.example.json: $JOKER_EXAMPLE_SRC" >&2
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
  HERMES_ROOT="$PROJECT_DIR/.hermes"
else
  HERMES_ROOT=${HERMES_HOME:-"$HOME/.hermes"}
  case "$HERMES_ROOT" in
    /*) ;;
    *) HERMES_ROOT="$(pwd)/$HERMES_ROOT" ;;
  esac
fi

PLUGINS_DIR="$HERMES_ROOT/plugins"
PLUGIN_DEST="$PLUGINS_DIR/esra-agents"
check_path "$HERMES_ROOT"
check_path "$PLUGINS_DIR"
check_path "$PLUGIN_DEST"

if [ "$REPAIR" -eq 0 ]; then
  if [ -e "$PLUGIN_DEST" ] || [ -L "$PLUGIN_DEST" ]; then
    echo "error: plugin already exists: $PLUGIN_DEST" >&2
    echo "Remove or move it explicitly before reinstalling (or pass --repair)." >&2
    exit 1
  fi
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
else
  DATA_DIR="$HERMES_ROOT/esra/data"
fi
check_path "$DATA_DIR"

python3 -I - \
  "$PACKAGE_ROOT" \
  "$DEFAULT_PACKAGE_ROOT" \
  "$PLUGIN_MANIFEST_SRC" \
  "$PLUGIN_INIT_SRC" \
  "$PLUGIN_WAKEUP_SRC" \
  "$HERMES_ROOT" \
  "$PLUGINS_DIR" \
  "$PLUGIN_DEST" \
  "$REPAIR" \
  "$PROFILE" \
  "$JOKER_EXAMPLE_SRC" \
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
    default_package_root_raw,
    manifest_src_raw,
    init_src_raw,
    wakeup_src_raw,
    hermes_root_raw,
    plugins_dir_raw,
    plugin_dest_raw,
    repair_raw,
    profile,
    joker_example_raw,
    data_dir_raw,
) = sys.argv[1:]

package_root = Path(os.path.abspath(package_root_raw))
default_package_root = Path(os.path.abspath(default_package_root_raw))
runtime_import_root = (
    package_root / "runtime"
    if (package_root / "runtime" / "esra_paths.py").is_file()
    else default_package_root / "runtime"
)
sys.path.insert(0, str(runtime_import_root))
from esra_paths import refuse_symlink, secure_dir, secure_open  # noqa: E402

repair = repair_raw == "1"
manifest_src = Path(os.path.abspath(manifest_src_raw))
init_src = Path(os.path.abspath(init_src_raw))
wakeup_src = Path(os.path.abspath(wakeup_src_raw))
hermes_root = Path(os.path.abspath(hermes_root_raw))
plugins_dir = Path(os.path.abspath(plugins_dir_raw))
plugin_dest = Path(os.path.abspath(plugin_dest_raw))
joker_example = Path(os.path.abspath(joker_example_raw))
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


for directory in (hermes_root, plugins_dir, plugin_dest):
    ensure_owned_dir(directory)

copy_file_atomic(manifest_src, plugin_dest / "plugin.yaml", mode=0o600)
copy_file_atomic(init_src, plugin_dest / "__init__.py", mode=0o600)
copy_file_atomic(wakeup_src, plugin_dest / "review_wakeup.py", mode=0o700)
copy_file_atomic(package_root / "esra-conformance.json", plugin_dest / "esra-conformance.json", mode=0o600)
copy_file_atomic(package_root / "VERSION", plugin_dest / "VERSION", mode=0o600)

write_json_atomic(
    plugin_dest / "esra-profile.json",
    {"profile": profile, "data_dir": str(data_dir)},
    mode=0o600,
)

copy_tree_clean(package_root / "runtime", plugin_dest / "runtime")

skills_src = package_root / "skills"
skills_dest = plugin_dest / "skills"
verify_tree_clean(skills_src)
ensure_owned_dir(skills_dest)
for skill_dir in sorted(skills_src.iterdir()):
    if skill_dir.is_dir():
        copy_tree_clean(skill_dir, skills_dest / skill_dir.name)
    elif skill_dir.is_file():
        copy_file_atomic(skill_dir, skills_dest / skill_dir.name, mode=0o600)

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

echo "Installed native ESRA Agents plugin ($PROFILE) in $PLUGIN_DEST"
echo "ESRA data directory: $DATA_DIR"
echo "Enable it with: hermes plugins enable esra-agents"
if [ "$MODE" = "project" ]; then
  echo "Note: Hermes discovers project plugins when HERMES_ENABLE_PROJECT_PLUGINS=1 is set."
fi
echo "Restart the Hermes gateway or start a fresh Hermes session."
