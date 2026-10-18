# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""Read-only helpers for browsing an agent's rotating session logs.

The agent logger writes ``<Class>-<id>.md`` and, after each context
compression, rotates to ``<Class>-<id>-snap-N.md``. These helpers discover
those files, parse the compression metadata from a snap frontmatter, and render
one text page. They never write anything and never raise for missing or
unreadable files.
"""
import os
import re
import time

PAGE_SIZE = 40
LINE_DISPLAY_LIMIT = 110


def log_dir(agent):
    """The folder holding that agent's base + snap-N log files, or None."""
    try:
        logger = getattr(agent, 'logger', None)
        path = str(getattr(logger, 'log_path', '') or '')
        folder = os.path.dirname(path) if path else ''
        if folder:
            return folder
    except Exception:
        pass
    try:
        session = getattr(agent, 'session', None)
        folder = str(getattr(session, 'log_dir', '') or '')
        return folder or None
    except Exception:
        return None


def log_files(agent):
    """Ordered log files for an agent: base first, then snap-N ascending."""
    folder = log_dir(agent)
    if not folder:
        return []
    config = getattr(agent, 'config', None)
    class_name = str(getattr(config, 'name', '') or '')
    agent_id = str(getattr(agent, 'agent_id', '') or '')
    if not class_name or not agent_id:
        return []
    base_name = '%s-%s.md' % (class_name, agent_id)
    snap_re = re.compile(
        r'^' + re.escape('%s-%s-snap-' % (class_name, agent_id)) + r'(\d+)\.md$')
    try:
        names = os.listdir(folder)
    except Exception:
        return []
    entries = []
    for name in names:
        if name == base_name:
            entries.append({'name': name, 'path': os.path.join(folder, name),
                            'kind': 'base', 'index': 0, 'label': 'base'})
            continue
        match = snap_re.match(name)
        if match:
            index = int(match.group(1))
            entries.append({'name': name, 'path': os.path.join(folder, name),
                            'kind': 'snap', 'index': index,
                            'label': 'snap-%d' % index})
    entries.sort(key=lambda entry: (0 if entry['kind'] == 'base' else 1,
                                    entry['index']))
    for entry in entries:
        _enrich(entry)
    return entries


def _enrich(entry):
    """Add size/mtime plus the compression metadata parsed from frontmatter."""
    try:
        stat = os.stat(entry['path'])
        entry['size'] = stat.st_size
        entry['mtime'] = time.strftime('%Y-%m-%d %H:%M',
                                       time.localtime(stat.st_mtime))
    except Exception:
        entry['size'] = None
        entry['mtime'] = '-'
    fields = {}
    try:
        with open(entry['path'], 'r', encoding='utf-8', errors='replace') as handle:
            for _ in range(30):
                line = handle.readline()
                if not line:
                    break
                line = line.rstrip('\n')
                if line.strip() == '---':
                    if fields:
                        break
                    continue
                if ':' in line:
                    key, value = line.split(':', 1)
                    fields[key.strip()] = value.strip().strip('"').strip("'")
    except Exception:
        fields = {}
    entry['fields'] = fields
    if fields.get('snap_label'):
        entry['label'] = fields['snap_label']
    return entry


def summary(entry):
    """One-line description of what produced this log file."""
    fields = entry.get('fields') or {}
    if entry.get('kind') == 'snap':
        head = 'snap #%s %s' % (fields.get('snap_index') or entry.get('index'),
                                fields.get('snap_label') or '')
    else:
        head = 'base log'
    bits = [head.strip()]
    if fields.get('stage'):
        bits.append('stage ' + fields['stage'])
    if fields.get('before_tokens') and fields.get('after_tokens'):
        bits.append('%s -> %s tokens (est.)'
                    % (fields['before_tokens'], fields['after_tokens']))
    return '[' + ' | '.join(bit for bit in bits if bit) + ']'


def render_page(entry, page, page_size, position=None, total_files=None):
    """Render one page of a log FILE; returns (text, page, pages)."""
    try:
        with open(entry['path'], 'r', encoding='utf-8', errors='replace') as handle:
            lines = handle.read().splitlines()
    except Exception as exc:
        return ('cannot read %s: %s' % (entry.get('name'), exc), 1, 1)
    total = len(lines)
    try:
        page_size = max(1, min(200, int(page_size)))
    except (TypeError, ValueError):
        page_size = PAGE_SIZE
    pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(int(page), pages))
    start = (page - 1) * page_size
    end = min(total, start + page_size)
    where = ''
    if position is not None and total_files:
        where = ' %d/%d' % (position, total_files)
    out = ['log%s: %s  %s' % (where, entry.get('name'), summary(entry)),
           'lines %d-%d of %d  (page %d/%d)'
           % (start + 1 if total else 0, end, total, page, pages)]
    for idx in range(start, end):
        body = lines[idx].rstrip()
        if len(body) > LINE_DISPLAY_LIMIT:
            body = body[:LINE_DISPLAY_LIMIT - 3] + '...'
        out.append('%5d | %s' % (idx + 1, body))
    out.append('nav: n=next  p=prev  g <page>  d <line>  '
               'f=next file  b=prev file  l=list  q=quit')
    return ('\n'.join(out), page, pages)


def resolve(files, operand):
    """Resolve base|snap-N|a 1-based index to a position in ``files``."""
    token = str(operand or '').strip().lower()
    if token in ('', 'base', '0'):
        # Only a REAL base file can be opened as base; otherwise let the
        # caller warn instead of silently showing snap-1.
        if files and files[0].get('kind') == 'base':
            return 0
        return None
    for pos, entry in enumerate(files):
        if token == str(entry.get('name', '')).lower():
            return pos
        if token == str(entry.get('label', '')).lower():
            return pos
    match = re.match(r'^snap-?(\d+)$', token)
    if match:
        wanted = int(match.group(1))
        for pos, entry in enumerate(files):
            if (entry.get('kind') == 'snap'
                    and int(entry.get('index') or 0) == wanted):
                return pos
    try:
        index = int(token)
    except (TypeError, ValueError):
        return None
    if 1 <= index <= len(files):
        return index - 1
    return None
