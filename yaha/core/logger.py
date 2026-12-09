# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

import json
import os
import re
from datetime import datetime

# A frontmatter scalar is written bare only when every character is known-safe
# and it is not a YAML keyword; everything else is JSON-quoted (valid YAML).
_SAFE_FRONT_MATTER = re.compile(r'^[A-Za-z0-9_./()+-]+$')
_NUMBER = re.compile(r'^-?\d+(\.\d+)?$')
_YAML_KEYWORDS = {'true', 'false', 'null', 'yes', 'no', 'on', 'off', '~'}

class AgentLogger:
    def __init__(self, session, agent_class, agent_id, caller_id=None, task=None):
        self.session = session
        self.agent_class = agent_class
        self.agent_id = agent_id
        self.caller_id = caller_id
        self.task = task
        self.log_path = session.get_log_path(agent_class, agent_id)
        self._last_logged_turn = None
        self._logged_count = 0
        # Rotation state: each context compression starts a NEW active log file
        # (<Class>-<id>-snap-N.md) and leaves the previous one frozen for review.
        self._snap_count = 0
        self._snap_extra_front_matter = []
        self.session.ensure_log_dir()
        self._initialize_log()

    def set_task(self, task):
        self.task = task
        # A rotated (snap) log is a LIVE continuation log: never truncate it.
        # A new task on the same agent APPENDS, so the file keeps mirroring the
        # context window it was opened for and the compressed history survives.
        if getattr(self, '_snap_count', 0) > 0:
            self._append_new_task_header()
            return
        self._initialize_log()

    def _append_new_task_header(self):
        """Append a new-task block to the ACTIVE log without truncating it."""
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write("## New Task\n\n")
                if self.task:
                    f.write(f"task: {self._front_matter_value(self.task)}\n\n")
                f.write("---\n\n")
            # The next task starts from a FRESH history (iter_run always rebuilds
            # it), so the incremental cursor must restart at 0 - otherwise
            # log_turn() slices the new system/user prompts away.
            self._logged_count = 0
            self._last_logged_turn = None
        except Exception:
            pass

    def _format_reasoning(self, content):
        if not isinstance(content, str):
            return content
        # Replace <reasoning>...</reasoning> with collapsible HTML details/summary fold
        pattern = r"<reasoning>(.*?)</reasoning>"
        replacement = r"<details>\n<summary>🧠 Thought Process (Reasoning)</summary>\n\n\1\n</details>"
        return re.sub(pattern, replacement, content, flags=re.DOTALL | re.IGNORECASE)

    def _register_log_in_index(self):
        index_path = os.path.join(self.session.workspace_dir, ".yaha", "Logs.md")
        time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # In Obsidian, the path relative to vault root should be used for links.
        # Since the vault is usually opened at the workspace root:
        rel_log_path = os.path.join(".yaha", "logs", self.session.folder_name, f"{self.agent_class}-{self.agent_id}.md")
        
        link_title = f"{self.agent_class} ({self.agent_id}) - {time_str}"
        task_snippet = ""
        if self.task:
            task_snippet = self.task.strip().split('\n')[0]
            if len(task_snippet) > 60:
                task_snippet = task_snippet[:60] + "..."
            task_snippet = f" | `{task_snippet}`"
            
        index_line = f"- [[{rel_log_path}|{link_title}]]{task_snippet}\n"
        
        file_existed = os.path.exists(index_path)
        with open(index_path, "a", encoding="utf-8") as f:
            if not file_existed:
                f.write("# YAHA Session Execution Logs Index\n\n")
            f.write(index_line)

    def _front_matter_value(self, value):
        """Render one frontmatter value: single line, valid YAML, never empty.

        Bare scalars are kept readable; anything containing YAML-significant
        characters (``: `` , ``#``, a leading ``[``/``{``/``*``/``&``/``%``/``@``)
        or a YAML keyword is rendered as a quoted JSON string, which is also a
        valid YAML double-quoted scalar.
        """
        text = str(value if value is not None else '-')
        text = ' '.join(text.split())
        if not text:
            return "'-'"
        if text == '-':
            # A bare '-' is a YAML sequence entry, not a scalar.
            return json.dumps(text)
        if text.lower() in _YAML_KEYWORDS:
            return json.dumps(text)
        # Keep plain numbers readable, but ONLY real decimal numbers: float() also
        # accepts 1_000 / nan / inf, which YAML would read back as a different type.
        if _NUMBER.match(text):
            return text
        if _SAFE_FRONT_MATTER.match(text):
            return text
        return json.dumps(text)

    def _base_front_matter_fields(self):
        fields = [
            ("agent_class", self.agent_class),
            ("agent_id", self.agent_id),
        ]
        if self.caller_id:
            fields.append(("caller", self.caller_id))
        if self.task:
            fields.append(("task", self.task))
        return fields

    def _build_front_matter(self, extra_fields=None):
        fields = self._base_front_matter_fields()
        fields.extend(extra_fields or [])
        content = "---\n"
        for key, value in fields:
            content += f"{key}: {self._front_matter_value(value)}\n"
        content += "---\n\n"
        return content

    def _initialize_log(self):
        # A rotated (snap) log keeps its compression metadata in the frontmatter,
        # even when a later set_task/log_full_history re-initializes the file.
        content = self._build_front_matter(
            getattr(self, '_snap_extra_front_matter', [])
        )

        log_existed = os.path.exists(self.log_path)

        with open(self.log_path, "w", encoding="utf-8") as f:
            f.write(content)

        if not log_existed:
            try:
                self._register_log_in_index()
            except Exception:
                pass

    def log_turn(self, turn_number, message_history):
        """Flushes only the new messages added to history in this turn."""
        if not hasattr(self, '_logged_count'):
            self._logged_count = 0
        
        new_msgs = message_history[self._logged_count:]
        
        with open(self.log_path, "a", encoding="utf-8") as f:
            if new_msgs:
                # Write turn header ONLY ONCE per turn to keep logs clean
                if self._last_logged_turn != turn_number:
                    f.write(f"## Turn {turn_number}\n\n")
                    self._last_logged_turn = turn_number
                    
                for msg in new_msgs:
                    f.write(f"### {msg['role'].capitalize()}\n\n")
                    f.write(f"{self._format_reasoning(msg['content'])}\n\n")
                    f.write("---\n\n")
        
        self._logged_count = len(message_history)

    def log_compression(self, note, heading=True):
        """Appends a compression marker to the log. Full original content stays intact.

        ``heading=False`` appends only the note: after a rotation the new file
        already opens with the ``## Context Compressed`` heading, so repeating it
        would make "count the compressions" ambiguous.
        """
        with open(self.log_path, "a", encoding="utf-8") as f:
            if heading:
                f.write("## Context Compressed\n\n")
            f.write(f"{note}\n\n")
            f.write("---\n\n")
        self._last_logged_turn = None

    def _render_history(self, message_history, include_system=True):
        """Render messages as markdown turns (shared by full-history + snap logs)."""
        chunks = []
        turn_counter = 1
        for msg in message_history or []:
            role = msg.get("role", "user")
            if role == "system" and not include_system:
                continue
            content = msg.get("content")
            if not isinstance(content, str):
                content = str(content)
            # Reconstruct turn headers only on real user prompts (exclude tool results)
            is_real_user_turn = (
                role == "user"
                and not content.startswith("TOOL RESULT (")
                and not content.startswith("COMPRESSED TOOL RESULT")
            )
            if is_real_user_turn:
                chunks.append(f"## Turn {turn_counter}\n\n")
                turn_counter += 1
            chunks.append(f"### {role.capitalize()}\n\n")
            chunks.append(f"{self._format_reasoning(content)}\n\n")
            chunks.append("---\n\n")
        return "".join(chunks)

    def _seed_snap_count_once(self):
        """Start numbering after any snap files already on disk (resume-safe)."""
        if getattr(self, '_snap_scanned', False):
            return
        self._snap_scanned = True
        try:
            prefix = f"{self.agent_class}-{self.agent_id}-snap-"
            pattern = re.compile(re.escape(prefix) + r'(\d+)\.md$')
            highest = 0
            for name in os.listdir(self.session.log_dir):
                match = pattern.match(name)
                if match:
                    highest = max(highest, int(match.group(1)))
            self._snap_count = max(self._snap_count, highest)
        except Exception:
            pass

    def _report_rotation_failure(self, exc):
        """Surface a rotation failure ONCE per logger (never raises)."""
        if getattr(self, '_rotation_failure_reported', False):
            return
        self._rotation_failure_reported = True
        try:
            self.log_error('snap-log-rotation',
                           f'could not start a snap log: {exc}')
        except Exception:
            pass

    def get_snap_log_path(self, index):
        """Path of the N-th snap log, inside the SAME session log folder."""
        filename = f"{self.agent_class}-{self.agent_id}-snap-{index}.md"
        return os.path.join(self.session.log_dir, filename)

    def _register_snap_log_in_index(self, path, index, label):
        index_path = os.path.join(self.session.workspace_dir, ".yaha", "Logs.md")
        time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rel_log_path = os.path.join(self.session.log_dir, os.path.basename(path))
        link_title = (f"{self.agent_class} ({self.agent_id}) - "
                      f"snap #{index} {label} - {time_str}")
        index_line = f"- [[{rel_log_path}|{link_title}]]\n"
        file_existed = os.path.exists(index_path)
        with open(index_path, "a", encoding="utf-8") as f:
            if not file_existed:
                f.write("# YAHA Session Execution Logs Index\n\n")
            f.write(index_line)

    def rotate_after_compression(self, message_history, note, label='compression', **meta):
        """Start a NEW active log file for the post-compression context.

        The snap file becomes the live log - every later append goes there - and
        carries the compression metadata in its YAML frontmatter. The previous
        file is left untouched (frozen for review).

        Fail-soft by design: logging must never break a run, so on any error the
        active log simply stays where it was (returns None).
        """
        try:
            self._seed_snap_count_once()
            index = self._snap_count + 1
            path = self.get_snap_log_path(index)
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)

            previous = os.path.basename(self.log_path) if self.log_path else '-'
            extra = [
                ("snap_index", index),
                ("snap_label", label),
                ("previous_log", previous),
                ("rotated_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            ]
            for key, value in meta.items():
                if value is None:
                    continue
                extra.append((key, value))

            content = self._build_front_matter(extra)
            content += "## Context Compressed\n\n"
            content += f"{note}\n\n"
            content += "---\n\n"
            content += self._render_history(message_history, include_system=True)

            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

            # Only after the file is safely written do we switch the active log.
            self._snap_count = index
            self._snap_extra_front_matter = extra
            self.log_path = path
            self._logged_count = len(message_history or [])
            self._last_logged_turn = None
            try:
                self._register_snap_log_in_index(path, index, label)
            except Exception:
                pass
            return path
        except Exception as exc:
            self._report_rotation_failure(exc)
            return None

    def log_compression_restart(self, message_history, note, label='compression', **meta):
        """Rotate to a NEW snap log holding the post-compression context.

        Kept under its historical name so existing callers keep working; the
        rotation (and its fail-soft behaviour) lives in `rotate_after_compression`.
        """
        rotated = self.rotate_after_compression(
            message_history, note, label=label, **meta)
        if rotated is not None:
            return rotated
        # Fail-soft fallback: keep the historical single-file behaviour.
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write("## Context Compressed\n\n")
                f.write(f"{note}\n\n")
                f.write("---\n\n")
                f.write(self._render_history(message_history, include_system=True))
            self._logged_count = len(message_history or [])
            self._last_logged_turn = None
        except Exception as exc:
            # The last silent path: a fallback write that fails must still be visible.
            self._report_rotation_failure(exc)
        return None

    def log_full_history(self, message_history):
        """Rewrites the log with the full history."""
        self._initialize_log()
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(self._render_history(message_history, include_system=False))

        # Reset logged counters to keep incremental appending working correctly
        self._logged_count = len(message_history)
        self._last_logged_turn = None

    # --- silent recovered-error channel -----------------------------------

    ERROR_LOG_MESSAGE_LIMIT = 2000

    def _format_error_field(self, value):
        """Render one error-log field: single line, never empty, no raw separators.

        Whitespace runs (including newlines) collapse to a single space, and the
        literal field delimiter ``|`` is backslash-escaped, so a multi-line
        provider payload can neither break the one-line-per-entry rule nor forge
        an extra ``key=value`` field on the line.
        """
        text = str(value if value is not None else '-')
        text = ' '.join(text.split())
        text = text.replace('|', '\\|')
        return text if text else '-'

    def log_error(self, category, message, stage=None, turn=None, attempt=None, extra=None):
        """Append one recovered-error entry to the session error log.

        Silent by design: nothing is printed and NO failure here may propagate -
        a logging problem must never be able to break a run. The file is
        append-only with one fixed-format line per entry so it stays greppable:

            <timestamp> | error | category=.. | agent=.. | stage=.. | turn=.. | attempt=.. | msg=..

        One open+write per entry keeps interleaving between concurrent
        sub-agents in the same session to whole lines.
        """
        try:
            get_path = getattr(self.session, 'get_error_log_path', None)
            if get_path is None:
                return
            path = get_path()
            ensure_dir = getattr(self.session, 'ensure_error_log_dir', None)
            if ensure_dir is not None:
                ensure_dir()

            parts = [
                datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'error',
                'category=' + self._format_error_field(category),
                'agent=' + self._format_error_field(
                    f'{self.agent_class}({self.agent_id})'
                ),
                'stage=' + self._format_error_field(stage),
                'turn=' + self._format_error_field(turn),
                'attempt=' + self._format_error_field(attempt),
            ]
            if extra:
                try:
                    for key, value in dict(extra).items():
                        parts.append(
                            self._format_error_field(key) + '=' + self._format_error_field(value)
                        )
                except Exception:
                    parts.append('extra=' + self._format_error_field(extra))

            body = self._format_error_field(message)
            if len(body) > self.ERROR_LOG_MESSAGE_LIMIT:
                body = body[:self.ERROR_LOG_MESSAGE_LIMIT] + ' [truncated]'
            parts.append('msg=' + body)

            with open(path, 'a', encoding='utf-8') as f:
                f.write(' | '.join(parts) + '\n')
        except Exception:
            # Logging must never break the run.
            return
