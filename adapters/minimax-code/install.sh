#!/bin/sh
set -eu
umask 077

usage() {
  cat <<'EOF'
Usage: install.sh (--project <dir> | --user) [--profile observational|tactical]
EOF
}

MODE=""
PROJECT_INPUT=""
PROFILE="observational"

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

ADAPTER_DIR="$PACKAGE_ROOT/adapters/minimax-code"
for required in \
  "$ADAPTER_DIR/hooks.json" \
  "$ADAPTER_DIR/hooks.tactical.json" \
  "$ADAPTER_DIR/joker-config.example.json" \
  "$ADAPTER_DIR/adapter.json" \
  "$PACKAGE_ROOT/runtime/esra_paths.py" \
  "$PACKAGE_ROOT/runtime/esra_hook.py" \
  "$PACKAGE_ROOT/runtime/esra_joker.py" \
  "$PACKAGE_ROOT/skills" \
  "$PACKAGE_ROOT/VERSION"; do
  if [ ! -e "$required" ]; then
    echo "error: missing MiniMax Code package input: $required" >&2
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
  MINIMAX_ROOT="$PROJECT_DIR/.minimax"
  SKILLS_BASE="$PROJECT_DIR/.agents/skills"
else
  MINIMAX_ROOT=${MINIMAX_HOME:-"$HOME/.minimax"}
  SKILLS_BASE="$MINIMAX_ROOT/skills"
fi

HOOKS_DEST="$MINIMAX_ROOT/hooks.json"
RUNTIME_DEST="$MINIMAX_ROOT/esra-runtime"

check_path "$MINIMAX_ROOT"
check_path "$HOOKS_DEST"
check_path "$RUNTIME_DEST"
check_path "$SKILLS_BASE"

if [ -e "$HOOKS_DEST" ] || [ -L "$HOOKS_DEST" ]; then
  echo "error: hooks.json already exists: $HOOKS_DEST" >&2
  echo "Remove or move it explicitly before reinstalling." >&2
  exit 1
fi

if [ -e "$RUNTIME_DEST" ] || [ -L "$RUNTIME_DEST" ]; then
  echo "error: esra-runtime already exists: $RUNTIME_DEST" >&2
  echo "Remove or move it explicitly before reinstalling." >&2
  exit 1
fi

for skill_dir in "$PACKAGE_ROOT"/skills/esra-*; do
  [ -d "$skill_dir" ] || continue
  skill_name=$(basename -- "$skill_dir")
  check_path "$SKILLS_BASE/$skill_name"
  if [ -e "$SKILLS_BASE/$skill_name" ] || [ -L "$SKILLS_BASE/$skill_name" ]; then
    echo "error: skill already exists: $SKILLS_BASE/$skill_name" >&2
    echo "Remove or move it explicitly before reinstalling." >&2
    exit 1
  fi
done

if [ "$PROFILE" = "tactical" ]; then
  HOOKS_SRC="$ADAPTER_DIR/hooks.tactical.json"
  DATA_DIR=${MINIMAX_HOOKS_DATA:-"$MINIMAX_ROOT/esra"}
  CONFIG_DEST="$DATA_DIR/joker-config.json"
  check_path "$DATA_DIR"
  check_path "$CONFIG_DEST"
else
  HOOKS_SRC="$ADAPTER_DIR/hooks.json"
fi

write_new_file() {
  python3 -I - "$PACKAGE_ROOT/runtime" "$@" <<'PY'
import os
import sys
from pathlib import Path

runtime, source, destination, kind, *directories = sys.argv[1:]
sys.path.insert(0, runtime)
from esra_paths import DESCRIPTOR_PATHS, secure_dir, secure_open

try:
    if not DESCRIPTOR_PATHS:
        raise ValueError("the installer requires descriptor-relative file creation")
    for directory in directories:
        secure_dir(Path(directory))
    data = Path(source).read_bytes()
    if kind == "hooks":
        data = data.replace(b"/runtime/", b"/esra-runtime/")
    fd = secure_open(Path(destination), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
except (OSError, ValueError) as exc:
    sys.exit(f"error: {exc}")
PY
}

write_new_file "$HOOKS_SRC" "$HOOKS_DEST" hooks "$MINIMAX_ROOT" "$SKILLS_BASE"

mkdir "$RUNTIME_DEST"
chmod 700 "$RUNTIME_DEST"
for item in "$PACKAGE_ROOT"/runtime/*; do
  base=$(basename -- "$item")
  case "$base" in
    __pycache__|*.pyc) continue ;;
  esac
  cp -R "$item" "$RUNTIME_DEST/$base"
  case "$base" in
    *.py) chmod 700 "$RUNTIME_DEST/$base" ;;
    *) chmod 600 "$RUNTIME_DEST/$base" ;;
  esac
done

for skill_dir in "$PACKAGE_ROOT"/skills/esra-*; do
  [ -d "$skill_dir" ] || continue
  skill_name=$(basename -- "$skill_dir")
  target_skill="$SKILLS_BASE/$skill_name"
  mkdir "$target_skill"
  chmod 700 "$target_skill"
  for item in "$skill_dir"/*; do
    [ -e "$item" ] || continue
    base=$(basename -- "$item")
    case "$base" in
      __pycache__|*.pyc) continue ;;
    esac
    cp -R "$item" "$target_skill/$base"
    if [ -f "$target_skill/$base" ]; then
      chmod 600 "$target_skill/$base"
    fi
  done
done

if [ "$PROFILE" = "tactical" ] && [ ! -e "$CONFIG_DEST" ]; then
  write_new_file "$ADAPTER_DIR/joker-config.example.json" "$CONFIG_DEST" config "$DATA_DIR"
fi

echo "Installed ESRA MiniMax Code ($PROFILE profile) in $MINIMAX_ROOT"
echo "Installed skills in $SKILLS_BASE"
if [ "$MODE" = "project" ]; then
  echo "Enable the project hook in MiniMax Code Settings -> Hooks -> Project."
fi
