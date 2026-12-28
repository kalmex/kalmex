"""A confirmed write, described from the provider's stored fields."""
from datetime import date, timedelta

from services import locale_format as lf
from services.workspace_settings import Settings


def _when(row, settings):
    from services.brain.words import words
    day = row.get('due_day') or row.get('start')
    if not day:
        return ''
    end = row.get('end')
    if row.get('due_day') or len(str(day)) == 10:
        first = date.fromisoformat(str(day))
        start = lf.fmt_date(first, settings, style='weekday')
        # Calendar all-day ends are exclusive. A task day is never an instant.
        if end and not row.get('due_day'):
            last = date.fromisoformat(str(end)) - timedelta(days=1)
            if last > first:
                return words('work.saved.period', start=start, end=lf.fmt_date(last, settings, style='weekday'))
        return start
    first = lf.to_local(lf.stored_instant(day, settings), settings)
    if not first:
        return ''
    start = lf.fmt_datetime(first, settings, style='weekday')
    last = lf.to_local(lf.stored_instant(end, settings), settings)
    if not last:
        return start
    finish = (lf.fmt_time(last, settings) if last.date() == first.date()
              else lf.fmt_datetime(last, settings, style='weekday'))
    return words('work.saved.period', start=start, end=finish)


def what_only(line):
    """A stored saved line without where to find the thing: a list of many says that nowhere."""
    from services.brain.words import words
    text = str(line or '')
    for tool in ('create_task', 'add_calendar_block', 'save_customer'):
        text = text.removesuffix(' ' + words(f'work.where.{tool}'))
    return text


def saved_line(spec, content, answer, clock):
    from services.brain.words import words
    if spec.kind != 'record':
        return None
    row = answer if isinstance(answer, dict) else {}
    what = next((row[k].strip() for k in ('title', 'name', 'summary')
                 if isinstance(row.get(k), str) and row[k].strip()), None)
    if what and spec.name == 'save_customer' and row.get('saved') == 'already_there':
        return words('work.saved.existing', what=what)
    if not what:
        if any(k == 'id' or k.endswith('_id') for k in row):
            what = words('work.saved.unknown')
        elif spec.summary:
            what = spec.summary(content)
        if not what:
            return None
    settings = Settings(timezone=getattr(clock, 'timezone', None) or lf.zone_name(),
                        language=getattr(clock, 'language', None) or lf.lang())
    try:
        when = _when(row, settings)
    except (ValueError, OverflowError):
        when = ''  # A malformed date cannot undo a confirmed write.
    if when:
        what = words('work.saved.dated', what=what, when=when)
    line = words('work.saved.line', what=what.rstrip('.'))
    try:
        where = words(f'work.where.{spec.name}')
    except KeyError:
        return line
    return words('work.saved.located', line=line, where=where)
