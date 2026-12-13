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

ADAPTER_DIR="$PACKAGE_ROOT/adapters/antigravity"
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
    echo "error: missing Antigravity package input: $required" >&2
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
  AGY_ROOT="$PROJECT_DIR/.agents"
  SKILLS_BASE="$AGY_ROOT/skills"
else
  AGY_ROOT=${AGY_CONFIG_HOME:-"$HOME/.gemini/config"}
  case "$AGY_ROOT" in
    /*) ;;
    *) AGY_ROOT="$(pwd)/$AGY_ROOT" ;;
  esac
  SKILLS_BASE="$AGY_ROOT/skills"
fi

HOOKS_DEST="$AGY_ROOT/hooks.json"
RUNTIME_DEST="$AGY_ROOT/esra-runtime"

check_path "$AGY_ROOT"
check_path "$HOOKS_DEST"
check_path "$RUNTIME_DEST"
check_path "$SKILLS_BASE"

if [ "$REPAIR" -eq 0 ]; then
  if [ -e "$HOOKS_DEST" ] || [ -L "$HOOKS_DEST" ]; then
    echo "error: hooks.json already exists: $HOOKS_DEST" >&2
    echo "Remove or move it explicitly before reinstalling (or pass --repair)." >&2
    exit 1
  fi

  if [ -e "$RUNTIME_DEST" ] || [ -L "$RUNTIME_DEST" ]; then
    echo "error: esra-runtime already exists: $RUNTIME_DEST" >&2
    echo "Remove or move it explicitly before reinstalling (or pass --repair)." >&2
    exit 1
  fi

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
elif [ "$MODE" = "user" ] && [ -n "${PLUGIN_DATA:-}" ]; then
  case "$PLUGIN_DATA" in
    /*) DATA_DIR="$PLUGIN_DATA" ;;
    *) DATA_DIR="$(pwd)/$PLUGIN_DATA" ;;
  esac
else
  DATA_DIR="$AGY_ROOT/esra"
fi
check_path "$DATA_DIR"

if [ "$PROFILE" = "tactical" ]; then
  HOOKS_SRC="$ADAPTER_DIR/hooks.tactical.json"
  CONFIG_DEST="$DATA_DIR/joker-config.json"
  check_path "$CONFIG_DEST"
else
  HOOKS_SRC="$ADAPTER_DIR/hooks.json"
  CONFIG_DEST=""
fi

python3 -I - "$PACKAGE_ROOT" "$HOOKS_SRC" "$HOOKS_DEST" "$AGY_ROOT" "$RUNTIME_DEST" "$SKILLS_BASE" "$REPAIR" "$PROFILE" "$ADAPTER_DIR/joker-config.example.json" "$DATA_DIR" "$CONFIG_DEST" <<'PY'
import json
import os
import secrets
import shlex
import shutil
import stat
import sys
import tempfile
from pathlib import Path

(
    package_root_raw,
    hooks_src_raw,
    hooks_dest_raw,
    agy_root_raw,
    runtime_dest_raw,
    skills_base_raw,
    repair_raw,
    profile,
    config_example_raw,
    data_dir_raw,
    config_dest_raw,
) = sys.argv[1:]

package_root = Path(package_root_raw)
sys.path.insert(0, str(package_root / "runtime"))
from esra_paths import DESCRIPTOR_PATHS, refuse_symlink, secure_dir, secure_open

repair = repair_raw == "1"
hooks_src = Path(hooks_src_raw)
hooks_dest = Path(os.path.abspath(hooks_dest_raw))
agy_root = Path(os.path.abspath(agy_root_raw))
runtime_dest = Path(os.path.abspath(runtime_dest_raw))
skills_base = Path(os.path.abspath(skills_base_raw))
config_example = Path(config_example_raw)
data_dir = Path(os.path.abspath(data_dir_raw))
config_dest = Path(os.path.abspath(config_dest_raw)) if config_dest_raw else None

FLAT_EVENTS = {"SessionStart", "PreInvocation", "PostInvocation", "Stop"}
GROUPED_EVENTS = {"PreToolUse", "PostToolUse"}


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


ALL_EVENTS = FLAT_EVENTS | GROUPED_EVENTS
KNOWN_TEMPLATE_ROOT = "${PLUGIN_ROOT:-${AGY_CONFIG_HOME:-$HOME/.gemini/config}}"
ALLOWED_CMD_SUFFIXES = {"", "> /dev/null; echo '{}'", ">/dev/null; echo '{}'", "; echo '{}'"}


def is_owned_esra_handler(handler: object) -> bool:
    if not isinstance(handler, dict):
        return False
    cmd = handler.get("command")
    if not isinstance(cmd, str):
        return False
    stripped = cmd.strip()
    lead = stripped
    suffix = ""
    for candidate_suffix in ("> /dev/null; echo '{}'", ">/dev/null; echo '{}'", "; echo '{}'"):
        if stripped.endswith(candidate_suffix):
            lead = stripped[: -len(candidate_suffix)].strip()
            suffix = candidate_suffix
            break
    if suffix not in ALLOWED_CMD_SUFFIXES:
        return False
    try:
        tokens = shlex.split(lead)
    except ValueError:
        return False
    if len(tokens) < 4 or Path(tokens[0]).name != "python3":
        return False
    script = tokens[1]
    script_name = Path(script).name
    if script_name not in {"esra_hook.py", "esra_joker.py"}:
        return False
    if not (
        script == str(runtime_dest / script_name)
        or script.endswith(f"/esra-runtime/{script_name}")
        or script in {f"./runtime/{script_name}", f"{KNOWN_TEMPLATE_ROOT}/runtime/{script_name}"}
    ):
        return False
    idx = 2
    if script_name == "esra_joker.py":
        if idx >= len(tokens) or tokens[idx] != "hook":
            return False
        idx += 1
    saw_host = False
    saw_mode = script_name == "esra_hook.py"
    while idx < len(tokens):
        flag = tokens[idx]
        if idx + 1 >= len(tokens):
            return False
        val = tokens[idx + 1]
        if flag == "--host":
            if val != "antigravity":
                return False
            saw_host = True
        elif flag == "--mode" and script_name == "esra_joker.py":
            if val not in {"observational", "tactical"}:
                return False
            saw_mode = True
        elif flag == "--event":
            if val not in ALL_EVENTS:
                return False
        elif flag == "--data-dir":
            if not val:
                return False
        else:
            return False
        idx += 2
    return saw_host and saw_mode


def render_desired_obj() -> dict:
    parsed = json.loads(hooks_src.read_text(encoding="utf-8"))
    joker_script = shlex.quote(str(runtime_dest / "esra_joker.py"))
    hook_script = shlex.quote(str(runtime_dest / "esra_hook.py"))
    data_arg = shlex.quote(str(data_dir))
    block = parsed.get("esra-lifecycle")
    if not isinstance(block, dict):
        raise ValueError(f"missing esra-lifecycle block in {hooks_src}")
    for event_name, entries in block.items():
        if event_name in FLAT_EVENTS:
            for handler in entries:
                handler["command"] = (
                    f"python3 {joker_script} hook --host antigravity --mode tactical --event {event_name} --data-dir {data_arg}"
                    if profile == "tactical"
                    else f"python3 {hook_script} --host antigravity --event {event_name} --data-dir {data_arg} > /dev/null; echo '{{}}'"
                )
        elif event_name in GROUPED_EVENTS:
            for group in entries:
                for handler in group.get("hooks", []):
                    handler["command"] = (
                        f"python3 {joker_script} hook --host antigravity --mode tactical --event {event_name} --data-dir {data_arg}"
                        if profile == "tactical"
                        else f"python3 {hook_script} --host antigravity --event {event_name} --data-dir {data_arg} > /dev/null; echo '{{}}'"
                    )
    return parsed


def render_desired_bytes() -> bytes:
    return (json.dumps(render_desired_obj(), indent=2) + "\n").encode("utf-8")


def _clean_esra_reserved_block(block: object) -> dict | None:
    if not isinstance(block, dict):
        raise ValueError("hooks.json hook block 'esra-lifecycle' must be an object")
    cleaned: dict = {}
    has_foreign = False
    for key, val in block.items():
        if key == "enabled":
            cleaned["enabled"] = val
            continue
        if key in FLAT_EVENTS:
            if not isinstance(val, list):
                raise ValueError(f"hooks.json 'esra-lifecycle.{key}' must be a list")
            kept = [h for h in val if not is_owned_esra_handler(h)]
            if kept:
                cleaned[key] = kept
                has_foreign = True
        elif key in GROUPED_EVENTS:
            if not isinstance(val, list):
                raise ValueError(f"hooks.json 'esra-lifecycle.{key}' must be a list")
            kept_groups = []
            for group in val:
                if not isinstance(group, dict):
                    raise ValueError(f"hooks.json group in 'esra-lifecycle.{key}' must be an object")
                handlers = group.get("hooks")
                if not isinstance(handlers, list):
                    raise ValueError(f"hooks.json group in 'esra-lifecycle.{key}' missing handlers list")
                foreign = [h for h in handlers if not is_owned_esra_handler(h)]
                if foreign:
                    kept_group = dict(group)
                    kept_group["hooks"] = foreign
                    kept_groups.append(kept_group)
                    has_foreign = True
            if kept_groups:
                cleaned[key] = kept_groups
        else:
            cleaned[key] = val
            has_foreign = True
    return cleaned if has_foreign else None


def render_hooks_bytes() -> bytes:
    desired = render_desired_obj()
    if not hooks_dest.exists() and not hooks_dest.is_symlink():
        return (json.dumps(desired, indent=2) + "\n").encode("utf-8")
    refuse_symlink(hooks_dest)
    fd = secure_open(hooks_dest, os.O_RDONLY)
    with os.fdopen(fd, "rb") as stream:
        existing_bytes = stream.read(256 * 1024 + 1)
    if len(existing_bytes) > 256 * 1024:
        raise ValueError(f"existing hooks.json exceeds 256 KiB limit: {hooks_dest}")
    text = existing_bytes.decode("utf-8", errors="strict")
    if not text.strip():
        return (json.dumps(desired, indent=2) + "\n").encode("utf-8")
    try:
        existing = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"hooks.json is invalid JSON; back up or repair it explicitly before --repair: {hooks_dest}"
        ) from exc
    if not isinstance(existing, dict):
        raise ValueError(f"hooks.json must be a JSON object: {hooks_dest}")

    merged: dict = {}
    esra_disabled = False
    existing_esra = existing.get("esra-lifecycle")
    if existing_esra is not None and not isinstance(existing_esra, dict):
        raise ValueError("hooks.json hook block 'esra-lifecycle' must be an object")
    if isinstance(existing_esra, dict) and existing_esra.get("enabled") is False:
        esra_disabled = True
        print(
            f"warning: preserving enabled=false on esra-lifecycle in {hooks_dest}; ESRA hooks remain disabled.",
            file=sys.stderr,
        )

    for block_name, block_val in existing.items():
        if block_name == "esra-lifecycle":
            foreign_part = _clean_esra_reserved_block(block_val)
            if foreign_part:
                custom_key = "esra-lifecycle-custom"
                while custom_key in existing or custom_key in merged:
                    custom_key += "-kept"
                merged[custom_key] = foreign_part
            continue
        merged[block_name] = block_val

    esra_block = dict(desired["esra-lifecycle"])
    if esra_disabled:
        esra_block = {"enabled": False, **esra_block}
    merged["esra-lifecycle"] = esra_block
    return (json.dumps(merged, indent=2) + "\n").encode("utf-8")


def write_exclusive(dest: Path, data: bytes) -> None:
    fd = secure_open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)


def write_atomic_replace(dest: Path, data: bytes) -> None:
    refuse_symlink(dest)
    parent = secure_dir(dest.parent)
    tmp_path = parent / f".{dest.name}.tmp.{secrets.token_hex(8)}"
    try:
        fd = secure_open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
        refuse_symlink(dest)
        os.replace(tmp_path, dest)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def copy_clean_tree(src: Path, dest: Path, *, executable_py: bool) -> None:
    secure_dir(dest)
    for item in sorted(src.iterdir()):
        if item.name == "__pycache__" or item.name.endswith(".pyc"):
            continue
        if item.is_symlink():
            raise ValueError(f"refusing symlinked source item: {item}")
        target = dest / item.name
        if item.is_dir():
            copy_clean_tree(item, target, executable_py=executable_py)
        elif item.is_file():
            with os.fdopen(secure_open(item, os.O_RDONLY), "rb") as src_stream:
                data = src_stream.read()
            mode = 0o700 if (executable_py and item.suffix in {".py", ".sh"}) else 0o600
            fd = secure_open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(data)


def install_directory(src: Path, dest: Path, *, executable_py: bool) -> None:
    refuse_symlink(dest)
    parent = secure_dir(dest.parent)
    if dest.exists() or dest.is_symlink():
        if not repair:
            raise ValueError(f"destination already exists: {dest}")
        verify_tree_clean(dest)
    stage_dir = Path(tempfile.mkdtemp(prefix=f".esra-stage-{dest.name}-", dir=parent))
    os.chmod(stage_dir, 0o700)
    backup_dir = None
    try:
        copy_clean_tree(src, stage_dir, executable_py=executable_py)
        if dest.exists():
            backup_dir = parent / f".esra-old-{dest.name}-{secrets.token_hex(6)}"
            os.replace(dest, backup_dir)
        os.replace(stage_dir, dest)
        if backup_dir is not None and backup_dir.exists():
            verify_tree_clean(backup_dir)
            shutil.rmtree(backup_dir)
    except BaseException:
        if backup_dir is not None and backup_dir.exists() and not dest.exists():
            os.replace(backup_dir, dest)
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        raise


try:
    if not DESCRIPTOR_PATHS:
        raise ValueError("the installer requires descriptor-relative file creation")

    skill_dirs = sorted(p for p in (package_root / "skills").glob("esra-*") if p.is_dir())
    if not skill_dirs:
        raise ValueError("no canonical esra-* skills found in package")

    refuse_symlink(agy_root)
    refuse_symlink(skills_base)
    refuse_symlink(hooks_dest)
    refuse_symlink(runtime_dest)
    refuse_symlink(data_dir)
    if repair:
        verify_tree_clean(runtime_dest)
        for skill_dir in skill_dirs:
            verify_tree_clean(skills_base / skill_dir.name)
    if config_dest is not None:
        refuse_symlink(config_dest)
        if config_dest.exists():
            fd = secure_open(config_dest, os.O_RDONLY)
            os.close(fd)

    secure_dir(agy_root)
    secure_dir(skills_base)
    secure_dir(data_dir)

    hooks_bytes = render_hooks_bytes() if repair else render_desired_bytes()
    if repair and (hooks_dest.exists() or hooks_dest.is_symlink()):
        write_atomic_replace(hooks_dest, hooks_bytes)
    else:
        write_exclusive(hooks_dest, hooks_bytes)

    install_directory(package_root / "runtime", runtime_dest, executable_py=True)
    for skill_dir in skill_dirs:
        install_directory(skill_dir, skills_base / skill_dir.name, executable_py=False)

    if profile == "tactical" and config_dest is not None:
        if not config_dest.exists() and not config_dest.is_symlink():
            write_exclusive(config_dest, config_example.read_bytes())
except (OSError, ValueError) as exc:
    sys.exit(f"error: {exc}")
PY

if [ "$REPAIR" -eq 1 ]; then
  ACTION="Repaired"
else
  ACTION="Installed"
fi
echo "$ACTION ESRA Antigravity ($PROFILE profile) in $AGY_ROOT"
echo "Skills location: $SKILLS_BASE"
echo "Data location: $DATA_DIR"
if [ "$PROFILE" = "tactical" ] && [ -f "$CONFIG_DEST" ]; then
  echo "Tactical config: $CONFIG_DEST"
fi
