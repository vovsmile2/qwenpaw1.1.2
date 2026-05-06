# -*- coding: utf-8 -*-
# flake8: noqa: E501
# pylint: disable=line-too-long
"""Workspace skill tools: skills_list, skill_view, skill_manage.

These operate on the current agent workspace ``skills/`` directory and
``skill.json`` manifest via :class:`~qwenpaw.agents.skills_manager.SkillService`.
Tool JSON schemas are derived from signatures and docstrings (AgentScope), like
other QwenPaw tools.
"""

import json
import logging
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal

from agentscope.message import TextBlock
from agentscope.tool import ToolResponse

from qwenpaw.agents.skills_manager import (
    SkillInfo,
    SkillService,
    _normalize_skill_dir_name,
    _scan_skill_dir_or_raise,
    get_workspace_skills_dir,
)
from qwenpaw.agents.utils.file_handling import read_text_file_with_encoding_fallback
from qwenpaw.config.context import get_current_workspace_dir
from qwenpaw.constant import WORKING_DIR
from qwenpaw.security.skill_scanner import SkillScanError

logger = logging.getLogger(__name__)

# Set to True when skill_manage mutates workspace skills (for post-run reload).
skill_workspace_mutation_occurred: ContextVar[bool] = ContextVar(
    "skill_workspace_mutation_occurred",
    default=False,
)

_MAX_SKILL_MD_CHARS = 100_000
_MAX_SUPPORTING_FILE_BYTES = 1_048_576
_ALLOWED_SUBDIRS = frozenset({"references", "templates", "scripts", "assets"})
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

def _workspace_service() -> SkillService:
    wd = get_current_workspace_dir() or WORKING_DIR
    return SkillService(Path(wd))


def _json_tool_response(payload: dict[str, Any]) -> ToolResponse:
    return ToolResponse(
        content=[
            TextBlock(
                type="text",
                text=json.dumps(payload, ensure_ascii=False),
            ),
        ],
    )


def _list_entry_meta(info: SkillInfo) -> dict[str, Any]:
    return {
        "name": info.name,
        "description": (info.description or "")[:1024],
        "source": info.source,
    }


def _validate_skill_name(name: str) -> str | None:
    if not name or not name.strip():
        return "Skill name is required."
    n = name.strip()
    if len(n) > 64:
        return "Skill name exceeds 64 characters."
    if not _NAME_RE.match(n):
        return (
            "Invalid skill name. Use lowercase letters, numbers, "
            "hyphens, dots, and underscores; must start with a letter or digit."
        )
    return None


def _validate_support_path(rel: str) -> str | None:
    if not rel or not str(rel).strip():
        return "file_path is required."
    normalized = str(rel).replace("\\", "/").strip()
    if ".." in normalized or normalized.startswith("/"):
        return "Invalid path."
    parts = Path(normalized).parts
    if not parts or parts[0] not in _ALLOWED_SUBDIRS:
        allowed = ", ".join(sorted(_ALLOWED_SUBDIRS))
        return f"Path must start with one of: {allowed}"
    if len(parts) < 2:
        return "Provide a file path under a subdirectory, e.g. references/notes.md"
    return None


def _resolve_under_skill(skill_dir: Path, rel: str) -> tuple[Path | None, str | None]:
    err = _validate_support_path(rel)
    if err:
        return None, err
    normalized = rel.replace("\\", "/").strip()
    target = (skill_dir / normalized).resolve()
    root = skill_dir.resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None, "Path escapes skill directory."
    return target, None


def _is_builtin_skill(svc: SkillService, name: str) -> bool:
    for info in svc.list_all_skills():
        if info.name == name:
            return info.source == "builtin"
    return False


async def skills_list(category: str | None = None) -> ToolResponse:
    """List available skills (name, description, source). Use skill_view(name) for full SKILL.md.

    Args:
        category (`str`, optional):
            Optional filter string matched against skill names (substring, case-insensitive).
    """
    try:
        svc = _workspace_service()
        skills = svc.list_all_skills()
        rows: list[dict[str, Any]] = [_list_entry_meta(i) for i in skills]
        if category and str(category).strip():
            cat = str(category).strip().lower()
            rows = [
                r
                for r in rows
                if cat in (r.get("name") or "").lower()
            ]
        rows.sort(key=lambda r: (r.get("name") or "").lower())
        return _json_tool_response(
            {
                "success": True,
                "skills": rows,
                "count": len(rows),
                "hint": "Use skill_view(name) for full SKILL.md; skill_manage to edit.",
            },
        )
    except Exception as exc:
        logger.warning("skills_list failed: %s", exc, exc_info=True)
        return _json_tool_response({"success": False, "error": str(exc)})


async def skill_view(
    name: str,
    file_path: str | None = None,
) -> ToolResponse:
    """Load a skill's main instructions (SKILL.md) or a supporting file under that skill.

    Supporting files live under references/, templates/, scripts/, or assets/.

    Args:
        name (`str`):
            Skill name; use skills_list to discover names.
        file_path (`str`, optional):
            Relative path within the skill, e.g. references/api.md or templates/x.yaml.
            Omit to read SKILL.md.
    """
    try:
        err = _validate_skill_name(name or "")
        if err:
            return _json_tool_response({"success": False, "error": err})
        skill_key = _normalize_skill_dir_name(name.strip())
        svc = _workspace_service()
        root = get_workspace_skills_dir(svc.workspace_dir) / skill_key
        skill_md = root / "SKILL.md"
        if not skill_md.is_file():
            return _json_tool_response(
                {
                    "success": False,
                    "error": f"Skill '{skill_key}' not found in this workspace.",
                },
            )
        if not file_path:
            text = read_text_file_with_encoding_fallback(skill_md)
            return _json_tool_response(
                {
                    "success": True,
                    "name": skill_key,
                    "skill_md": str(skill_md),
                    "content": text,
                },
            )
        target, perr = _resolve_under_skill(root, file_path)
        if perr or target is None:
            return _json_tool_response({"success": False, "error": perr or "path error"})
        if not target.is_file():
            return _json_tool_response(
                {"success": False, "error": f"File not found: {file_path}"},
            )
        raw = target.read_bytes()
        if len(raw) > _MAX_SUPPORTING_FILE_BYTES:
            return _json_tool_response(
                {
                    "success": False,
                    "error": f"File too large ({len(raw)} bytes; max {_MAX_SUPPORTING_FILE_BYTES}).",
                },
            )
        text = read_text_file_with_encoding_fallback(target)
        return _json_tool_response(
            {
                "success": True,
                "name": skill_key,
                "file_path": file_path,
                "content": text,
            },
        )
    except Exception as exc:
        logger.warning("skill_view failed: %s", exc, exc_info=True)
        return _json_tool_response({"success": False, "error": str(exc)})


def _mark_mutation() -> None:
    skill_workspace_mutation_occurred.set(True)


async def skill_manage(
    action: Literal[
        "create",
        "patch",
        "edit",
        "delete",
        "write_file",
        "remove_file",
    ],
    name: str,
    content: str | None = None,
    category: str | None = None,
    file_path: str | None = None,
    file_content: str | None = None,
    old_string: str | None = None,
    new_string: str | None = None,
    replace_all: bool = False,
) -> ToolResponse:
    """Manage workspace skills (procedural memory): create, patch, edit, delete, or files.

    Skills are stored under this workspace's skills/ directory and skill.json manifest.
    Actions: create (full SKILL.md + optional category); patch (old_string/new_string,
    preferred for small fixes); edit (full SKILL.md replacement for major changes);
    delete; write_file; remove_file under references/, templates/, scripts/, or assets/.

    Prefer creating or patching after non-trivial successes; confirm with the user before
    create/delete. For edit, read the skill with skill_view first and send the full updated
    SKILL.md as content.

    Args:
        action (`str`):
            One of: create, patch, edit, delete, write_file, remove_file.
        name (`str`):
            Skill directory name (lowercase, hyphens/underscores, max 64 chars). Must exist
            for patch, edit, delete, write_file, and remove_file.
        content (`str`, optional):
            Full SKILL.md text (YAML frontmatter + body). Required for create and edit.
        category (`str`, optional):
            Optional domain label for organization (e.g. devops, mlops); may be ignored in
            flat layouts.
        file_path (`str`, optional):
            Supporting file path under the skill. Required for write_file and remove_file
            (must start with references/, templates/, scripts/, or assets/). For patch,
            optional; defaults to SKILL.md when omitted.
        file_content (`str`, optional):
            File body for write_file.
        old_string (`str`, optional):
            Exact text to find for patch; include enough context to be unique unless
            replace_all is true.
        new_string (`str`, optional):
            Replacement text for patch (may be empty to delete the matched span).
        replace_all (`bool`, defaults to `False`):
            If true, patch replaces every occurrence of old_string instead of requiring a
            unique match.
    """
    act = (action or "").strip().lower()
    skill_key = _normalize_skill_dir_name(name.strip() if name else "")
    err = _validate_skill_name(skill_key)
    if err:
        return _json_tool_response({"success": False, "error": err})

    svc = _workspace_service()

    try:
        if act == "create":
            if not content or not str(content).strip():
                return _json_tool_response(
                    {"success": False, "error": "content is required for create."},
                )
            if len(content) > _MAX_SKILL_MD_CHARS:
                return _json_tool_response(
                    {
                        "success": False,
                        "error": f"SKILL.md exceeds {_MAX_SKILL_MD_CHARS} characters.",
                    },
                )
            created = svc.create_skill(
                name=skill_key,
                content=content,
                overwrite=False,
                enable=True,
            )
            if not created:
                return _json_tool_response(
                    {
                        "success": False,
                        "error": f"Skill '{skill_key}' already exists or could not be created.",
                    },
                )
            _mark_mutation()
            return _json_tool_response(
                {
                    "success": True,
                    "message": f"Skill '{created}' created.",
                    "name": created,
                },
            )

        if act == "edit":
            if not content or not str(content).strip():
                return _json_tool_response(
                    {"success": False, "error": "content is required for edit."},
                )
            if len(content) > _MAX_SKILL_MD_CHARS:
                return _json_tool_response(
                    {
                        "success": False,
                        "error": f"SKILL.md exceeds {_MAX_SKILL_MD_CHARS} characters.",
                    },
                )
            if _is_builtin_skill(svc, skill_key):
                return _json_tool_response(
                    {
                        "success": False,
                        "error": "Cannot replace SKILL.md for builtin skills.",
                    },
                )
            result = svc.save_skill(skill_name=skill_key, content=content)
            if not result.get("success"):
                return _json_tool_response(
                    {
                        "success": False,
                        "error": result.get("reason", "save_failed"),
                    },
                )
            _mark_mutation()
            return _json_tool_response(
                {
                    "success": True,
                    "message": f"Skill '{skill_key}' updated.",
                    "mode": result.get("mode"),
                },
            )

        if act == "patch":
            if old_string is None or str(old_string) == "":
                return _json_tool_response(
                    {"success": False, "error": "old_string is required for patch."},
                )
            if new_string is None:
                return _json_tool_response(
                    {
                        "success": False,
                        "error": "new_string is required for patch (use empty string to delete).",
                    },
                )
            if _is_builtin_skill(svc, skill_key):
                return _json_tool_response(
                    {
                        "success": False,
                        "error": "Cannot patch builtin skills.",
                    },
                )
            root = get_workspace_skills_dir(svc.workspace_dir) / skill_key
            if not root.is_dir():
                return _json_tool_response(
                    {"success": False, "error": f"Skill '{skill_key}' not found."},
                )
            if not file_path:
                md_path = root / "SKILL.md"
                text = md_path.read_text(encoding="utf-8")
                count = text.count(old_string)
                if count == 0:
                    return _json_tool_response(
                        {
                            "success": False,
                            "error": "old_string not found in SKILL.md.",
                        },
                    )
                if count > 1 and not replace_all:
                    return _json_tool_response(
                        {
                            "success": False,
                            "error": "old_string matches multiple locations; set replace_all or narrow context.",
                        },
                    )
                if replace_all:
                    new_text = text.replace(old_string, new_string)
                else:
                    new_text = text.replace(old_string, new_string, 1)
                res = svc.save_skill(skill_name=skill_key, content=new_text)
            else:
                target, perr = _resolve_under_skill(root, file_path)
                if perr or target is None:
                    return _json_tool_response({"success": False, "error": perr or "path"})
                if not target.is_file():
                    return _json_tool_response(
                        {"success": False, "error": f"File not found: {file_path}"},
                    )
                text = read_text_file_with_encoding_fallback(target)
                count = text.count(old_string)
                if count == 0:
                    return _json_tool_response(
                        {
                            "success": False,
                            "error": f"old_string not found in {file_path}.",
                        },
                    )
                if count > 1 and not replace_all:
                    return _json_tool_response(
                        {
                            "success": False,
                            "error": "Multiple matches; set replace_all or narrow old_string.",
                        },
                    )
                if replace_all:
                    new_text = text.replace(old_string, new_string)
                else:
                    new_text = text.replace(old_string, new_string, 1)
                target.write_text(new_text, encoding="utf-8")
                _scan_skill_dir_or_raise(root, skill_key)
                res = {"success": True}

            if not res.get("success", True):
                return _json_tool_response(
                    {"success": False, "error": res.get("reason", "patch_failed")},
                )
            _mark_mutation()
            return _json_tool_response(
                {
                    "success": True,
                    "message": f"Patched {'SKILL.md' if not file_path else file_path} in '{skill_key}'.",
                },
            )

        if act == "delete":
            if _is_builtin_skill(svc, skill_key):
                return _json_tool_response(
                    {
                        "success": False,
                        "error": "Cannot delete builtin skills.",
                    },
                )
            svc.disable_skill(skill_key)
            ok = svc.delete_skill(skill_key)
            if not ok:
                return _json_tool_response(
                    {
                        "success": False,
                        "error": f"Could not delete '{skill_key}' (missing or still enabled).",
                    },
                )
            _mark_mutation()
            return _json_tool_response(
                {
                    "success": True,
                    "message": f"Skill '{skill_key}' deleted.",
                },
            )

        if act == "write_file":
            if file_content is None:
                return _json_tool_response(
                    {
                        "success": False,
                        "error": "file_content is required for write_file.",
                    },
                )
            if _is_builtin_skill(svc, skill_key):
                return _json_tool_response(
                    {
                        "success": False,
                        "error": "Cannot add files to builtin skills.",
                    },
                )
            root = get_workspace_skills_dir(svc.workspace_dir) / skill_key
            if not root.is_dir():
                return _json_tool_response(
                    {"success": False, "error": f"Skill '{skill_key}' not found."},
                )
            if not file_path:
                return _json_tool_response(
                    {"success": False, "error": "file_path is required."},
                )
            target, perr = _resolve_under_skill(root, file_path)
            if perr or target is None:
                return _json_tool_response({"success": False, "error": perr or "path"})
            raw = file_content.encode("utf-8")
            if len(raw) > _MAX_SUPPORTING_FILE_BYTES:
                return _json_tool_response(
                    {
                        "success": False,
                        "error": f"File content is too large ({len(raw)} bytes).",
                    },
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(file_content, encoding="utf-8")
            _scan_skill_dir_or_raise(root, skill_key)
            _mark_mutation()
            return _json_tool_response(
                {
                    "success": True,
                    "message": f"Wrote {file_path} in skill '{skill_key}'.",
                },
            )

        if act == "remove_file":
            if _is_builtin_skill(svc, skill_key):
                return _json_tool_response(
                    {
                        "success": False,
                        "error": "Cannot remove files from builtin skills.",
                    },
                )
            root = get_workspace_skills_dir(svc.workspace_dir) / skill_key
            if not root.is_dir():
                return _json_tool_response(
                    {"success": False, "error": f"Skill '{skill_key}' not found."},
                )
            if not file_path:
                return _json_tool_response(
                    {"success": False, "error": "file_path is required."},
                )
            target, perr = _resolve_under_skill(root, file_path)
            if perr or target is None:
                return _json_tool_response({"success": False, "error": perr or "path"})
            if not target.is_file():
                return _json_tool_response(
                    {"success": False, "error": f"File not found: {file_path}"},
                )
            target.unlink()
            _scan_skill_dir_or_raise(root, skill_key)
            _mark_mutation()
            return _json_tool_response(
                {
                    "success": True,
                    "message": f"Removed {file_path} from skill '{skill_key}'.",
                },
            )

        return _json_tool_response(
            {
                "success": False,
                "error": (
                    f"Unknown action '{action}'. "
                    "Use: create, edit, patch, delete, write_file, remove_file."
                ),
            },
        )
    except SkillScanError as exc:
        return _json_tool_response({"success": False, "error": str(exc)})
    except Exception as exc:
        logger.warning("skill_manage failed: %s", exc, exc_info=True)
        return _json_tool_response({"success": False, "error": str(exc)})
