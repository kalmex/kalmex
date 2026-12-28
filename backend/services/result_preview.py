"""Bounded display text from saved answers, never from job instructions."""
import re


def plain(text: str) -> str:
    text = re.sub(r'^\s*```[^\n]*$', '', text, flags=re.M)
    text = re.sub(r'^\s*[-*_](?:\s*[-*_]){2,}\s*$', '', text, flags=re.M)
    text = re.sub(r'^\s*\|?\s*:?-{3,}.*$', '', text, flags=re.M)
    text = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'^\s*(?:[-+\u2022]|\d+[.)])\s+', '', text, flags=re.M)
    text = re.sub(r'[#*`_|>]', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def summary(answer: str) -> dict:
    fenced, title = False, ''
    for line in answer.splitlines():
        if line.strip().startswith('```'):
            fenced = not fenced
        elif not fenced and (heading := re.match(r'^\s*#{1,6}\s+(.+)', line)):
            title = plain(heading[1])[:120]
            break
    return {'report_title': title,
            'preview': plain(answer)[:240]}
