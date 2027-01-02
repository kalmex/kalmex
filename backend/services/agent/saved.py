"""The saved line of a confirmed write, as a list of many shows it."""


def what_only(line):
    """A stored saved line without where to find the thing: a list of many says that nowhere."""
    from services.brain.words import words
    text = str(line or '')
    for tool in ('create_task', 'add_calendar_block', 'save_customer'):
        text = text.removesuffix(' ' + words(f'work.where.{tool}'))
    return text
